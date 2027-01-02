import os
"""Fikir ve senaryo üretimi: Google Gemini veya Groq (ikisi de ücretsiz katman)."""
import json
import re
import time

import requests

from .common import env, log

DEFAULT_STRUCTURE = ("1. sahne izleyiciyi durduran bir kanca olsun, son sahne yorum yapmaya "
                     "veya takip etmeye teşvik etsin.")
GROQ_API = "https://api.groq.com/openai/v1/chat/completions"
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def _discover_models(key: str) -> list:
    """Hesabın erişebildiği 'flash' modellerini listeler (model adları değişirse diye)."""
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                         headers={"x-goog-api-key": key}, params={"pageSize": 200}, timeout=60)
        r.raise_for_status()
        names = [m["name"].split("/", 1)[1] for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
    except Exception as e:  # noqa: BLE001
        log("Model listesi alınamadı:", e)
        return []
    flash = [n for n in names if "flash" in n and "image" not in n
             and "tts" not in n and "live" not in n]
    return sorted(flash, key=lambda n: ("lite" in n, "preview" in n or "exp" in n))


def _gemini(prompt: str, models: list, temperature: float, _discovered: bool = False) -> str:
    key = env("GEMINI_API_KEY")
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature,
                             "responseMimeType": "application/json"},
    }
    last_err = None
    for model in models:
        for attempt in range(3):
            try:
                r = requests.post(API.format(model=model), json=body,
                                  headers={"x-goog-api-key": key}, timeout=120)
                if r.status_code == 401:
                    # Bazı yeni anahtar türleri başlık yerine ?key= ile kabul ediliyor
                    r = requests.post(API.format(model=model), json=body,
                                      params={"key": key}, timeout=120)
                if r.status_code == 401:
                    raise PermissionError(f"Gemini anahtarı reddedildi: {r.text[:300]}")
                if r.status_code == 429 or r.status_code >= 500:
                    last_err = f"{model}: HTTP {r.status_code}"
                    time.sleep(10 * (attempt + 1))
                    continue
                if r.status_code != 200:
                    last_err = f"{model}: HTTP {r.status_code} {r.text[:300]}"
                    break  # bu model çalışmıyor, sıradakine geç
                data = r.json()
                return data["candidates"][0]["content"]["parts"][0]["text"]
            except (requests.RequestException, KeyError, IndexError) as e:
                last_err = f"{model}: {e}"
                time.sleep(5)
        log("LLM modeli atlandı:", last_err)
    if not _discovered:
        extra = [m for m in _discover_models(key) if m not in models]
        if extra:
            log("Yapılandırılan modeller çalışmadı, bulunan modeller deneniyor:", extra[:3])
            return _gemini(prompt, extra[:3], temperature, _discovered=True)
    raise RuntimeError(f"Hiçbir Gemini modeli yanıt vermedi. Son hata: {last_err}")


def _groq(prompt: str, models: list, temperature: float, _discovered: bool = False) -> str:
    """Groq ücretsiz katmanı (OpenAI uyumlu API)."""
    key = env("GROQ_API_KEY")
    last_err = None
    for model in models:
        for attempt in range(4):
            try:
                r = requests.post(GROQ_API, timeout=120,
                                  headers={"Authorization": f"Bearer {key}"},
                                  json={"model": model, "temperature": temperature,
                                        "response_format": {"type": "json_object"},
                                        "messages": [
                                            {"role": "system",
                                             "content": "Yalnızca geçerli JSON döndür."},
                                            {"role": "user", "content": prompt}]})
                if r.status_code == 429:
                    # ücretsiz katman dakika başı token sınırı: Groq'un söylediği kadar bekle
                    msg = r.text[:300]
                    last_err = f"{model}: HTTP 429 {msg}"
                    if "per day" in msg or "(TPD)" in msg or "(RPD)" in msg:
                        break  # günlük sınır dolmuş, bekleyince düzelmez: sonraki modele geç
                    try:
                        wait = float(r.headers.get("retry-after", 0))
                    except ValueError:
                        wait = 0
                    wait = min(max(wait, 15 * (attempt + 1)), 75)
                    log(f"Groq sınırı ({model}), {wait:.0f} sn bekleniyor…")
                    time.sleep(wait)
                    continue
                if r.status_code >= 500:
                    last_err = f"{model}: HTTP {r.status_code}"
                    time.sleep(10 * (attempt + 1))
                    continue
                if r.status_code != 200:
                    last_err = f"{model}: HTTP {r.status_code} {r.text[:300]}"
                    break
                time.sleep(2)  # ardışık çağrılar arasında kısa ara (dakikalık sınır için)
                return r.json()["choices"][0]["message"]["content"]
            except (requests.RequestException, KeyError, IndexError) as e:
                last_err = f"{model}: {e}"
                time.sleep(5)
        log("Groq modeli atlandı:", last_err)
    if not _discovered:
        try:
            r = requests.get("https://api.groq.com/openai/v1/models", timeout=60,
                             headers={"Authorization": f"Bearer {key}"})
            ids = [m["id"] for m in r.json().get("data", []) if m.get("active", True)]
            extra = [m for m in ids if m not in models and not any(
                x in m for x in ("whisper", "tts", "guard", "playai", "orpheus", "safeguard", "allam"))]
        except Exception as e:  # noqa: BLE001
            log("Groq model listesi alınamadı:", e)
            extra = []
        if extra:
            log("Groq'ta bulunan modeller deneniyor:", extra[:3])
            return _groq(prompt, extra[:3], temperature, _discovered=True)
    raise RuntimeError(f"Hiçbir Groq modeli yanıt vermedi. Son hata: {last_err}")


def _call(prompt: str, llm_cfg: dict, temperature: float = 0.9) -> str:
    """Anahtarı tanımlı olan sağlayıcıları sırayla dener: önce Gemini, sonra Groq."""
    providers = []
    if env("GEMINI_API_KEY", required=False):
        providers.append(("Gemini", lambda: _gemini(prompt, llm_cfg["models"], temperature)))
    if env("GROQ_API_KEY", required=False):
        providers.append(("Groq", lambda: _groq(
            prompt, llm_cfg.get("groq_models", ["openai/gpt-oss-120b"]), temperature)))
    if not providers:
        raise RuntimeError("GEMINI_API_KEY veya GROQ_API_KEY secret'larından en az biri gerekli.")
    errors = []
    for name, fn in providers:
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            log(f"{name} başarısız:", e)
            errors.append(f"{name}: {str(e)[:250]}")
    raise RuntimeError(" | ".join(errors))


def _json(text: str):
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    return json.loads(text)


_TR = str.maketrans("şŞüÜıİğĞçÇöÖâÂîÎûÛ", "ssuuiiggccooaaiiuu")


def _norm(t: str) -> str:
    """Türkçe harfleri sadeleştirir, büyük/küçük harf ve noktalamayı yok sayar."""
    t = (t or "").translate(_TR).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def banned_hits(cfg: dict, text: str) -> list:
    """Kanalda kesinlikle geçmemesi gereken isimlerden metinde geçenleri döndürür.
    Tam ad veya soyadı (ör. 'Şükür', 'Sukur') yazılışından bağımsız yakalanır."""
    norm = _norm(text)
    hits = []
    for name in cfg["channel"].get("banned_names") or []:
        full = _norm(name)
        parts = [full] + [w for w in full.split()[1:] if len(w) > 3]  # tam ad + soyadı
        if any(re.search(rf"(?<![a-z0-9]){re.escape(p)}(?![a-z0-9])", norm) for p in parts):
            hits.append(name)
    return hits


def _all_text(d) -> str:
    if isinstance(d, dict):
        return " ".join(_all_text(v) for k, v in d.items() if k not in ("prompt", "search"))
    if isinstance(d, list):
        return " ".join(_all_text(v) for v in d)
    return str(d) if isinstance(d, str) else ""



def topic_options(cfg: dict, history: list, avoid_people: list | None = None,
                  news: list | None = None, today_events: list | None = None) -> list:
    """2 fikir: biri son günlerin futbol gündeminden, biri "tarihte bugün"/az bilinen bir
    hikâyeden. Gerçek kaynak metni fikre 'source' olarak eklenir; senaryo ve editör bunu kullanır."""
    ch = cfg["channel"]
    recent = "\n".join(f"- {t}" for t in history[-80:]) or "(henüz yok)"
    banned = list(dict.fromkeys((ch.get("banned_names") or []) + (avoid_people or [])))
    news_txt = "\n".join(f"[H{i}] {t}" for i, t in enumerate(news or [], 1)) or "(alınamadı)"
    day_txt = "\n".join(f"[T{i}] {t}" for i, t in enumerate(today_events or [], 1)) or "(alınamadı)"
    prompt = f"""Sen viral YouTube Shorts içerik stratejistisin.
Kanal konusu: {ch['niche']}
Dil: {ch['language']}
Hedef kitle: {ch['audience']}
Video formatı: {ch.get('structure') or DEFAULT_STRUCTURE}

Bugün için 2 FARKLI quiz video fikri öner:
1) GÜNCEL: Aşağıdaki son günlerin gerçek futbol haberlerinden birine dayansın (Türk veya dünya
   futbolu). Haberdeki somut olayı (gol, rekor, transfer, maç, ilginç an) bir quiz hikâyesine çevir.
   Haberde yazmayan bilgi uydurma.
2) ÖZGÜN: "Tarihte bugün" listesinden bir olaya dayansın; liste boşsa veya uygun değilse
   pek bilinmeyen, şaşırtıcı ama doğrulanabilir bir futbol hikâyesi seç (farklı ülkeler,
   kadın futbolu, alt ligler, kurallar, taktik, stadyumlar, sıra dışı rekorlar...).

{("BU VİDEO SAATİ İÇİN KONU TÜRÜ (iki fikir de buna uysun): " + os.environ["SLOT_HINT"]) if os.environ.get("SLOT_HINT", "").strip() and not os.environ.get("TOPIC_HINT", "").strip() else ""}
{("BUGÜNE ÖZEL İSTEK (iki fikir de buna uysun, kaynak listesi uymuyorsa kendi bildiğin doğrulanabilir hikâyeleri kullan): " + os.environ["TOPIC_HINT"]) if os.environ.get("TOPIC_HINT", "").strip() else ""}
KİTLE: {ch['audience']}
İLGİ ÇEKİCİLİK: Fikir ilk bakışta "bunu bilmiyordum!" dedirtmeli. Bu kitle nostalji (90'lar ve
2000'lerin Türk futbolu, milli takımın büyük anları, Avrupa kupası geceleri), büyük üçler ve
süperstarlarla ilgili tartışma yaratan tahmin sorularını sever. Tercih sırası:
(a) bugün/dün konuşulan büyük transfer, rekor, skandal olmayan ama şok edici an, büyük kulüp
veya süperstar içeren haber; (b) inanılmaz rekorlar, imkânsız görünen goller, tarihi geri
dönüşler, sıra dışı kurallar. Sıkıcı/bilinmeyen alt lig oyuncuları, doğum günü, sıradan maç
sonuçları, robotlar gibi futbol dışı konular ÖNERME. Başlık bir soru ve sayı/isim içersin.
Klişe ve çok işlenmiş hikâyelerden KAÇIN. Şu isimleri/olayları ana konu YAPMA (seçeneklerde
de kullanma): {", ".join(banned) or "-"}
Daha önce önerilen/işlenen konuları TEKRARLAMA:
{recent}

SON GÜNLERİN FUTBOL HABERLERİ:
{news_txt}

TARİHTE BUGÜN (futbol):
{day_txt}

Sadece şu JSON'u döndür:
{{"options": [
  {{"title": "kısa çarpıcı başlık (en fazla 70 karakter)", "pitch": "1 cümlelik özet",
    "source_ids": ["H3"], "people": ["konudaki ana kişi/takım adları"]}},
  {{"title": "...", "pitch": "...", "source_ids": ["T2"], "people": ["..."]}}
]}}"""
    data = _json(_call(prompt, cfg["llm"], temperature=0.9))
    pool = {f"H{i}": t for i, t in enumerate(news or [], 1)}
    pool.update({f"T{i}": t for i, t in enumerate(today_events or [], 1)})
    opts = []
    for o in data["options"][:2]:
        src = [pool[k] for k in o.get("source_ids", []) if k in pool]
        o["source"] = "\n".join(src)
        o["people"] = [p for p in o.get("people", []) if isinstance(p, str)]
        if banned_hits(cfg, _all_text(o) + " " + o["source"]):
            log("Yasaklı isim geçen fikir elendi:", o.get("title"))
            continue
        o = check_topic(cfg, o)
        if o:
            opts.append(o)
    return opts


def check_topic(cfg: dict, o: dict):
    """Fikirdeki iddiaları Wikipedia özetleri ve haber metniyle karşılaştırır.
    Yanlışsa düzeltir; doğrulanamıyorsa fikri eler."""
    evidence = wiki_for_names(o.get("people", [])[:3])
    if not evidence and not o.get("source"):
        if os.environ.get("TOPIC_HINT", "").strip():
            return o
        log("Fikir için kaynak bulunamadı, elendi:", o.get("title"))
        return None
    prompt = f"""Bir futbol quiz video fikrini doğrula. Fikirdeki her somut bilgiyi (oyuncunun
şu anki/eski kulübü, ülkesi, yılı, rekoru) aşağıdaki kaynaklarla karşılaştır.

FİKİR: {o['title']} | {o['pitch']}

HABER METNİ: {o.get('source') or '(yok)'}
WIKIPEDIA ÖZETLERİ:
{evidence or '(yok)'}

Kurallar: KENDİ BİLGİNİ KULLANMA, sadece kaynaklara bak. Kaynakla çelişen bilgi varsa
düzelt ("fixed"). Kaynaklarda dayanağı olmayan bir iddia varsa (ör. kaynakta geçmeyen bir
lig/kulüp/yıl) verdict "reject" ver.
Söylenti/transfer haberleri "iddia" diye anlatılmalı.
Sadece JSON: {{"verdict": "ok" | "fixed" | "reject", "title": "...", "pitch": "...", "note": "kısa gerekçe"}}"""
    try:
        r = _json(_call(prompt, cfg["llm"], temperature=0.1))
    except Exception as e:  # noqa: BLE001
        log("Fikir doğrulanamadı, olduğu gibi kullanılıyor:", e)
        return o
    v = r.get("verdict", "ok")
    log(f"Fikir kontrolü ({v}): {o['title']} -> {r.get('note', '')}")
    if v == "reject":
        return None
    if v == "fixed":
        o["title"] = r.get("title") or o["title"]
        o["pitch"] = r.get("pitch") or o["pitch"]
    return o


def script(cfg: dict, topic: dict, moods: list) -> dict:
    ch, v = cfg["channel"], cfg["video"]
    words = int(v["target_seconds"] * 2.3)
    visual_rule = (
        "Her sahne için görsel alanları:\n"
        "- prompt: yapay zekâ görsel üreticisi için 1-2 cümlelik İNGİLİZCE prompt. Sahnede "
        "anlatılanı birebir ve somut olarak göstersin (kim/ne, nerede, hangi dönem), "
        "fotogerçekçi, dikey kompozisyon. Yazı/harf/logo İÇERMESİN.\n"
        "- search: stok video sitelerinde kesin bulunabilecek 1-3 kelimelik somut İNGİLİZCE "
        "arama terimi (ör. 'egypt pyramid', 'honey bee flower'). Özel isim/soyut kavram yok.\n"
        "- search_alt: daha genel, tek kelimelik yedek arama terimi (ör. 'desert').")
    prompt = f"""Sen YouTube Shorts senaristisin.
Kanal konusu: {ch['niche']}
Dil: {ch['language']}
Tarz: {ch['style']}
Video konusu: {topic['title']} - {topic['pitch']}

Tam {v['scenes']} sahnelik, toplam yaklaşık {words} kelimelik bir seslendirme metni yaz.
Her sahne tek bir kısa cümle (en fazla 14 kelime). Video {v.get('max_seconds', 30)} saniyeyi GEÇMEMELİ, gereksiz söz yok.
Sahne yapısı: {ch.get('structure') or DEFAULT_STRUCTURE}
Kesin olmayan bilgiyi kesinmiş gibi sunma; emin olmadığın istatistik/tarih verme.
{visual_rule}
{('Görsel kuralları: ' + ch['visual_rules']) if ch.get('visual_rules') else ''}
music_mood: şu listeden videoya en uygun olan: {", ".join(moods)}

Sadece şu JSON'u döndür:
{{"title": "YouTube başlığı (en fazla 90 karakter, sonunda #Shorts)",
  "description": "2-3 cümlelik açıklama + 3-5 hashtag",
  "tags": ["etiket1", "etiket2", "..."],
  "music_mood": "...",
  "scenes": [{{"text": "seslendirilecek cümle", "prompt": "...", "search": "...", "search_alt": "..."}}]}}"""
    data = _json(_call(prompt, cfg["llm"], temperature=0.8))
    if "#shorts" not in data["title"].lower():
        data["title"] = (data["title"][:90] + " #Shorts").strip()
    data["title"] = data["title"][:100]
    return data


def quiz_script(cfg: dict, topic: dict, moods: list) -> dict:
    """Quiz formatı: hikâye -> soru -> seçenekler -> 3-2-1 sayaç -> cevap -> bilgi.
    Sahneleri kod kurar, LLM sadece içeriği yazar."""
    ch, v = cfg["channel"], cfg["video"]
    rules = ch.get("visual_rules", "")
    prompt = f"""Sen futbol kanalı için viral YouTube Shorts quiz senaristisin.
Kanal konusu: {ch['niche']}
Dil: {ch['language']}
Tarz: {ch['style']}
Video konusu: {topic['title']} - {topic['pitch']}
BİLGİ PAKETİ (senaryodaki HER somut bilgi buradan gelmeli; burada olmayan kulüp, yıl, sayı,
rekor YAZMA; doğru cevap burada açıkça yazmalı):
{topic.get('facts') or '(yok)'}
YASAK İSİMLER: {", ".join(ch.get("banned_names") or []) or "-"}. Bu isimler hikâyede, soruda,
seçeneklerde, açıklamada, başlıkta, HİÇBİR YERDE geçmeyecek.

Video tam olarak şu akışta olacak (toplam en fazla {v.get('max_seconds', 30)} saniye, yaklaşık 100 kelime):
(Video SORUYLA açılır; hikâye sorudan sonra gelir ve soruyu merak ettirerek destekler.
TOPLAM video 30-35 saniye olmalı: hikâye + soru + betimlemeler + bilgi toplam en fazla 65 kelime.)
1) story: EN FAZLA 2 KISA cümlelik, şaşırtıcı bir detayla merak uyandıran hikâye (toplam en fazla 28 kelime). Hikâye TEK bir olay/rekor/kişi
   etrafında dönmeli, her cümle bir öncekinin devamı olmalı (kopuk, genel cümleler yok).
   Bağlamı kur, gerilimi artır, son cümle cevabı vermeden soruya bağlansın.
   Hikâyede doğru cevabın adı/soyadı/takma adı KESİNLİKLE geçmesin, gizem korunmalı.
   Sadece çok iyi bilinen, kesin doğru bilgileri kullan. Örnek: "Dünya Kupası, herkesin dört yılda bir
   heyecanla beklediği turnuva." / "Tarihe geçen isimleri biliyor musun?" /
   "Bu isimlerden biri öyle bir şey yaptı ki, rekoru hâlâ kırılamadı."
2) question: hikâyeye bağlı tek, net soru (şıklara "A/B/C" diye atıf yapma) (seslendirme). question_screen: ekranda yazacak kısa
   hâli (en fazla 55 karakter).
3) options: 3 seçenek. Her biri için:
   - name: ekranda yazacak kısa isim (en fazla 22 karakter), ör. "Mauro Icardi"
   - intro: seslendirmede ismin ÖNÜNDE okunacak kısa, renkli betimleme (2-5 kelime), ör.
     "özel hayatıyla gündeme gelen", "Karpatların Maradonası", "bin gol rekorunu kıran efsane".
     Betimleme cevabı ele vermemeli, ama izleyiciyi gülümsetmeli/merakta bırakmalı.
   Biri kesin doğru, diğerleri inandırıcı olsun.
4) (sayaç kod tarafından eklenir)
5) answer_index: doğru seçeneğin sırası (0, 1 veya 2).
6) fact: cevapla ilgili 1 kısa şaşırtıcı bilgi + "Bildin mi? Yorumlara yaz!" (en fazla 14 kelime).

pronunciations: metinde geçen TÜM yabancı özel isimlerin (oyuncu, kulüp, şehir, ülke) ve
kısaltmaların Türkçe seslendirme motorunun doğru okuyacağı şekilde Türkçe harflerle yazılmış
okunuşu. Örnek: {{"Just Fontaine": "Jüst Fonten", "Miroslav Klose": "Miroslav Kloze",
"Zinedine Zidane": "Zinedin Zidan", "Manchester United": "Mençestır Yunayted", "FIFA": "Fifa"}}.
Türkçe isimleri ekleme.

KURALLAR: Cevap kesin, iyi bilinen ve doğrulanabilir bir gerçek olmalı. Emin olmadığın
rakam/tarih kullanma. Cümleler kısa ve seslendirmeye uygun olsun.

Her görsel için "prompt": yapay zekâ görsel üreticisi için 1-2 cümlelik İNGİLİZCE, fotogerçekçi,
dikey kompozisyon, sahneyi somut gösteren tarif; yazı/harf içermesin.
Görsel kuralları: {rules}
Ayrıca her görsel için "search": stok sitelerde aranacak 1-3 kelimelik İngilizce terim.
Görseller amatör görünmesin: MÜMKÜN OLAN HER SAHNEDE "photo" doldur (hikâyedeki gerçek kişi,
stadyum, kulüp; cevap dışındaki isimler serbest). "photo": Wikipedia/Commons'ta aranacak gerçek
kişi/stadyum/kulüp adı (ör. "Sergio Agüero", "Santiago Bernabéu Stadium"). Cevabı ele veren
sahnelerde (hikâye ve soru) cevabın fotoğrafını KULLANMA; cevap ve bilgi sahnelerinde kullan.

music_mood: şu listeden en uygunu: {", ".join(moods)}

Sadece şu JSON'u döndür:
{{"title": "Merak uyandıran YouTube başlığı, soru şeklinde (en fazla 90 karakter, sonunda #Shorts)",
  "description": "1-2 cümle + 3-5 hashtag (#futbol #quiz ...)",
  "tags": ["futbol", "quiz", "..."],
  "music_mood": "...",
  "story": [{{"text": "...", "prompt": "...", "search": "...", "photo": "(isteğe bağlı)"}}],
  "question": "...", "question_screen": "...",
  "question_visual": {{"prompt": "...", "search": "..."}},
  "options": [{{"name": "...", "intro": "..."}}, {{"name": "...", "intro": "..."}}, {{"name": "...", "intro": "..."}}],
  "answer_index": 0,
  "fact": "...",
  "fact_visual": {{"prompt": "...", "search": "...", "photo": "doğru cevabın adı"}},
  "pronunciations": {{"Yabancı İsim": "Türkçe okunuşu"}}}}"""
    d, problems = None, []
    for attempt in range(cfg["llm"].get("max_script_attempts", 3)):
        if attempt and problems:
            # seçenek isimleri değişmiş olabilir; kaynak paketini onlarla genişlet
            topic["facts"] = fact_pack(topic, [_opt_name(o) for o in (d or {}).get("options", [])[:3]])
        extra = ""
        if problems:
            extra = ("\n\nÖNCEKİ DENEMEDEKİ HATALAR (bunları tekrarlama, gerekirse farklı ve çok "
                     "iyi bilinen bir soru seç):\n- " + "\n- ".join(problems))
        cand = _json(_call(prompt + extra, cfg["llm"], temperature=0.8))
        if cfg["llm"].get("review", True):
            cand = review_quiz(cfg, topic, cand)
        problems = quiz_problems(cand, cfg)
        if not problems:
            problems = verify_claims(cfg, cand, fact_pack(
                topic, [_opt_name(o) for o in cand.get("options", [])[:3]]))
        if not problems:
            d = cand
            break
        log(f"Senaryo reddedildi ({attempt + 1}. deneme):", problems)
        d = cand
    if problems:
        raise RuntimeError("Doğrulamadan geçen senaryo yazılamadı: " + "; ".join(problems))
    return build_quiz(cfg, d)


def build_quiz(cfg: dict, d: dict) -> dict:
    """Quiz içeriğinden (story/question/options/answer_index/fact) sahneleri kurar."""
    ch = cfg["channel"]
    nums = ["1", "2", "3"]
    spoken = ["Bir", "İki", "Üç"]
    raw = d["options"][:3]
    opts = [(o.get("name") if isinstance(o, dict) else str(o)).strip() for o in raw]
    intros = [(o.get("intro") or "").strip() if isinstance(o, dict) else "" for o in raw]
    ai = int(d.get("answer_index", 0))
    ai = ai if 0 <= ai < len(opts) else 0
    qv, fv = d.get("question_visual", {}), d.get("fact_visual", {})
    story = [dict(kind="story", text=s["text"], prompt=s.get("prompt"), search=s.get("search"),
                  photo=s.get("photo"))
             for s in d["story"][:ch.get("max_story_sentences", 3)]]
    qscene = dict(kind="question", text=d["question"],
                  screen=d.get("question_screen") or d["question"],
                  prompt=qv.get("prompt"), search=qv.get("search"), photo=qv.get("photo"))
    if ch.get("question_first", True):
        # Video soruyla açılır (ilk 3 sn), ardından kısa CTA; hikâye soruyu destekler
        cta = d.get("hook_cta", ch.get("hook_cta", ""))
        if cta:
            qscene["text"] = f"{d['question']} {cta}"
        scenes = [qscene] + story
        qi = 0
    else:
        scenes = story + [qscene]
        qi = len(story)
    scenes.append(dict(kind="options",
                       text=" ".join(f"{spoken[i]}: {intros[i]} {o}.".replace("  ", " ")
                                     for i, o in enumerate(opts)),
                       options=[f"{nums[i]}) {o}" for i, o in enumerate(opts)],
                       screen=d.get("question_screen") or d["question"], same_visual=qi))
    think_s = ch.get("think_seconds", 2)
    if think_s:
        scenes.append(dict(kind="think", text="", options=scenes[-1]["options"],
                           screen=scenes[-1]["screen"], same_visual=qi, seconds=think_s,
                           banner=ch.get("think_text", "Düşünmek için 5 saniyen var!")))
    scenes.append(dict(kind="countdown", text="", options=scenes[-1]["options"],
                       screen=scenes[-1]["screen"], same_visual=qi,
                       banner="" if think_s else ch.get("think_text", "")))
    if d.get("poll"):
        # tahmin sorusu: doğru cevap yok, izleyiciden yorum istenir
        pv = d.get("poll_visual", {})
        scenes.append(dict(kind="fact", text=d["fact"], prompt=pv.get("prompt"),
                           search=pv.get("search"), photo=pv.get("photo")))
        return _finish_quiz(d, scenes)
    scenes.append(dict(kind="answer", text=f"Doğru cevap {['bir', 'iki', 'üç'][ai]}: {opts[ai]}!",
                       answer=f"{nums[ai]}) {opts[ai]}", prompt=fv.get("prompt"),
                       search=fv.get("search"), photo=fv.get("photo") or opts[ai]))
    scenes.append(dict(kind="fact", text=d["fact"], same_visual=len(scenes) - 1))
    return _finish_quiz(d, scenes)


def _finish_quiz(d: dict, scenes: list) -> dict:
    title = d["title"]
    if "#shorts" not in title.lower():
        title = (title[:90] + " #Shorts").strip()
    apply_pronunciations(scenes, d.get("pronunciations") or {})
    return {"title": title[:100], "description": d["description"], "tags": d.get("tags", []),
            "music_mood": d.get("music_mood", ""), "scenes": scenes}


def apply_pronunciations(scenes: list, mapping: dict):
    """Seslendirme için 'say' alanı üretir: yabancı isimler Türkçe okunuşla değiştirilir,
    ekranda görünen metin (text) aynı kalır."""
    pairs = sorted(((k, v) for k, v in mapping.items() if k and v), key=lambda kv: -len(kv[0]))
    for sc in scenes:
        say = sc.get("text", "")
        for k, v in pairs:
            say = re.sub(rf"(?<!\w){re.escape(k)}(?!\w)", v, say)
        sc["say"] = say


REVIEW_KEYS = {"story", "question", "options", "answer_index", "fact"}


def _opt_name(o) -> str:
    return (o.get("name") if isinstance(o, dict) else str(o)).strip()


def quiz_problems(d: dict, cfg: dict | None = None) -> list:
    """Kodla yapılan kesin kontroller: cevap hikâyede/soruda geçiyor mu, yapı doğru mu,
    editör bilgiden emin mi."""
    probs = []
    if not REVIEW_KEYS.issubset(d) or len(d.get("options", [])) < 3 or not d.get("story"):
        return ["Senaryo eksik alanlar içeriyor."]
    ai = d.get("answer_index")
    if not isinstance(ai, int) or not 0 <= ai < 3:
        return ["answer_index geçersiz."]
    answer = _opt_name(d["options"][ai])
    before = " ".join(s_.get("text", "") for s_ in d["story"]) + " " + d.get("question", "") \
        + " " + d.get("question_screen", "")
    low = before.lower()
    # cevabın tam adı ya da 3 harften uzun herhangi bir parçası (soyadı vb.) önce geçmemeli
    for part in [answer] + [p for p in re.split(r"[\s\-]+", answer) if len(p) > 3]:
        if re.search(rf"(?<!\w){re.escape(part.lower())}", low):
            probs.append(f"Cevap ('{answer}') hikâyede veya soruda geçiyor, cevap ele veriliyor.")
            break
    if cfg:
        hits = banned_hits(cfg, _all_text(d))
        if hits:
            probs.append("Yasaklı isim geçiyor: " + ", ".join(hits)
                         + ". Bu isimleri hiçbir yerde kullanma, gerekirse konuyu/seçenekleri değiştir.")
    names = [_opt_name(o).lower() for o in d["options"][:3]]
    if len(set(names)) < 3:
        probs.append("Seçenekler birbirinin aynısı.")
    conf = d.get("confidence")
    if isinstance(conf, (int, float)) and conf < 8:
        probs.append(f"Editör bilginin doğruluğundan emin değil (güven {conf}/10): "
                     f"{d.get('review_notes', '')}")
    return probs


def wiki_evidence(d: dict) -> str:
    """Seçeneklerdeki isimler için İngilizce Wikipedia özetlerini getirir (ücretsiz, anahtarsız)."""
    return wiki_for_names([_opt_name(o) for o in d.get("options", [])[:3]])


def wiki_for_names(names: list, big: int = 1) -> str:
    """İlk `big` isim için uzun metin (kariyer ayrıntısı), diğerleri için kısa özet."""
    ua = {"User-Agent": "shorts-otomasyon/1.0 (https://github.com/Faruksnl/shorts-otomasyon)"}
    out = []
    for idx, name in enumerate(names):
        try:
            r = requests.get("https://en.wikipedia.org/w/api.php", headers=ua, timeout=20, params={
                "action": "query", "list": "search", "srsearch": f"{name} football",
                "srlimit": 1, "format": "json"})
            hits = r.json().get("query", {}).get("search", [])
            if not hits:
                continue
            title = hits[0]["title"]
            # özet yerine makalenin düz metninin başı (kariyer, kulüpler, milli takım)
            r = requests.get("https://en.wikipedia.org/w/api.php", headers=ua, timeout=20, params={
                "action": "query", "prop": "extracts", "explaintext": 1, "titles": title,
                "format": "json", "redirects": 1})
            pages = r.json().get("query", {}).get("pages", {})
            extract = next(iter(pages.values()), {}).get("extract", "") if pages else ""
            extract = re.split(r"\n== (References|Notes|External links|Career statistics|Honours) ==",
                               extract)[0]
            if extract:
                out.append(f"- {name} → {title}: {extract[:3500 if idx < big else 900]}")
        except Exception as e:  # noqa: BLE001
            log("Wikipedia bilgisi alınamadı:", name, e)
    return "\n".join(out)


def fact_pack(topic: dict, extra_names: list | None = None) -> str:
    """Senaryonun dayanabileceği TEK bilgi kaynağı: haber metni, kullanıcının doğruladığı
    bilgiler (TOPIC_HINT) ve konudaki kişi/takımların Wikipedia özetleri."""
    parts = []
    if topic.get("source"):
        parts.append("HABER/OLAY METNİ:\n" + topic["source"])
    hint = os.environ.get("TOPIC_HINT", "").strip()
    if hint:
        parts.append("KULLANICININ VERDİĞİ DOĞRULANMIŞ BİLGİ:\n" + hint)
    people = list(dict.fromkeys(topic.get("people") or []))[:2]
    names = list(dict.fromkeys(people + (extra_names or [])))
    wiki = wiki_for_names(names[:5], big=max(1, len(people)))
    if wiki:
        parts.append("WIKIPEDIA ÖZETLERİ:\n" + wiki)
    return "\n\n".join(parts)


def verify_claims(cfg: dict, d: dict, pack: str) -> list:
    """Senaryodaki her bilgiyi SADECE bilgi paketine göre denetler (modelin kendi
    hafızasına güvenilmez). Desteklenmeyen/çelişen bilgiler sorun olarak döner."""
    ai = d.get("answer_index", 0)
    names = [_opt_name(o) for o in d.get("options", [])[:3]]
    answer = names[ai] if isinstance(ai, int) and 0 <= ai < len(names) else ""
    probs = []
    if not pack.strip():
        return ["Bu konu için hiçbir kaynak metni bulunamadı; doğrulanamayan konu kullanılmaz."]
    if answer and _norm(answer) not in _norm(pack):
        probs.append(f"Doğru cevap '{answer}' kaynak metinlerinde hiç geçmiyor; cevap kaynaktan gelmeli.")
    lines = [("hikâye", x.get("text", "")) for x in d.get("story", [])]
    lines += [("soru", d.get("question", "")),
              ("doğru cevap", f"Sorunun doğru cevabı: {answer}"),
              ("bilgi", d.get("fact", ""))]
    lines += [(f"seçenek betimlemesi", f"{(o.get('intro') or '')} {_opt_name(o)}")
              for o in d.get("options", [])[:3] if isinstance(o, dict)]
    numbered = "\n".join(f"{i}. [{k}] {t}" for i, (k, t) in enumerate(lines, 1))
    prompt = f"""Sen bir doğruluk denetçisisin. KENDİ BİLGİNİ KULLANMA. Aşağıdaki her cümledeki
somut bilgileri (kişi, kulüp, ülke, lig, yıl, sayı, rekor, transfer) SADECE KAYNAK METİNLERE
göre değerlendir.
- "supported": kaynakta açıkça var.
- "contradicted": kaynakla çelişiyor.
- "unsupported": kaynakta dayanağı yok.
- "no_claim": somut bilgi içermiyor (ör. "Bakalım bilecek misin?").
Seçenek betimlemelerinde yanlış şıklar için sadece "contradicted" önemli.

KAYNAK METİNLER:
{pack}

CÜMLELER:
{numbered}

Sadece JSON: {{"results": [{{"n": 1, "verdict": "...", "why": "kısa, kaynaktan alıntıyla"}}]}}"""
    try:
        res = _json(_call(prompt, cfg["llm"], temperature=0.0)).get("results", [])
    except Exception as e:  # noqa: BLE001
        return probs + [f"Doğruluk denetimi yapılamadı: {e}"]
    for r in res:
        try:
            k, t = lines[int(r.get("n")) - 1]
        except (TypeError, ValueError, IndexError):
            continue
        v = r.get("verdict")
        if v == "contradicted" or (v == "unsupported" and k != "seçenek betimlemesi"):
            probs.append(f"[{k}] '{t}' -> {v}: {r.get('why', '')}")
    log("Doğruluk denetimi:", "geçti" if not probs else probs)
    return probs


def review_quiz(cfg: dict, topic: dict, d: dict) -> dict:
    """İkinci bir yapay zekâ çağrısıyla senaryoyu editör gibi denetler ve düzeltir:
    hikâye akışı, soru-cevap doğruluğu, belirsiz bilgiler, Türkçe akıcılık."""
    ch = cfg["channel"]
    evidence = topic.get("facts") or wiki_evidence(d)
    prompt = f"""Sen titiz bir futbol editörü ve Türkçe metin yazarısın. Aşağıdaki YouTube Shorts
quiz senaryosunu denetle ve gerekiyorsa DÜZELT.

Kanal: {ch['niche']}
Konu: {topic['title']}

Kontrol listesi:
1. HİKÂYE AKIŞI: story cümleleri tek bir olay/kişi/rekor etrafında, birbirine mantıklı
   bağlanan akıcı bir anlatı mı? Her cümle bir öncekinin devamı olmalı, konudan kopuk,
   genel geçer veya birbirinden alakasız cümleler OLMAMALI. Son story cümlesi soruya doğal
   bir merakla geçmeli ("...öyle bir şey yaptı ki"). Gerekirse hikâyeyi baştan yaz.
2. DOĞRULUK: Her bilgi (isim, kulüp, lig, yıl, sayı, rekor) aşağıdaki KAYNAK METİNLERDE
   açıkça yazıyor olmalı. KENDİ HAFIZANA GÖRE BİLGİ EKLEME VE "DÜZELTME" YAPMA; yapay zekâ
   hafızası güncel futbol bilgisinde sık yanılıyor. Kaynakta olmayan bilgiyi çıkar, kaynakla
   çelişeni kaynağa göre düzelt. Doğru cevap kaynakta yazmalı. Transfer haberleri söylenti
   ise "iddia ediliyor/konuşuluyor" denebilir; kesinleşmiş gibi anlatma.
3. SORU-CEVAP: Sorunun tek bir doğru cevabı olmalı ve answer_index o seçeneği göstermeli.
   Diğer seçenekler yanlış ama inandırıcı olmalı. intro betimlemeleri cevabı ele vermemeli.
4. TÜRKÇE: Doğal, akıcı, konuşma diline uygun, kısa cümleler. Çeviri kokan ifade olmasın.
   UZUNLUK: story en fazla 2 cümle ve 28 kelime, question en fazla 12, her intro en fazla 5,
   fact en fazla 14 kelime. Metni UZATMA; gerekirse kısalt.
5. CEVAP SIZDIRMA YASAK: story cümleleri, question ve question_screen doğru cevabın adını,
   soyadını, takma adını ya da cevabı doğrudan ele veren detayı (ör. "ilk kırmızı kartı X
   gördü") ASLA içermemeli. Hikâye gizemi kurar, cevabı sadece answer ve fact söyler.
   Hikâyede cevap geçiyorsa hikâyeyi gizemli olacak şekilde yeniden yaz.
6. BETİMLEMELER: options[].intro alanları her seçenek için gerçeğe uygun olmalı
   (uyruk, mevki, takma ad doğru mu?).
7. pronunciations: metindeki tüm yabancı isimler için Türkçe okunuş eksiksiz olsun.

KAYNAK METİNLER (tek doğruluk ölçütü):
{evidence or "(kaynak yok)"}

Senaryo:
{json.dumps(d, ensure_ascii=False)}

Düzeltilmiş senaryoyu AYNI JSON şemasıyla döndür. Ek olarak:
- "review_notes": yaptığın değişiklikler (yoksa "değişiklik yok")
- "confidence": düzeltilmiş senaryodaki soru-cevap ve bilgilerin doğruluğundan ne kadar
  eminsin, 1-10 arası tam sayı (kaynaklarla doğrulandıysa 9-10)."""
    try:
        r = _json(_call(prompt, cfg["llm"], temperature=0.3))
        if not REVIEW_KEYS.issubset(r) or len(r.get("options", [])) < 3 \
                or not r.get("story") or not isinstance(r.get("answer_index"), int):
            log("Editör yanıtı eksik, ilk senaryo kullanılıyor.")
            return d
        log("Editör notları:", r.get("review_notes", "-"))
        for k in d:  # editörün atladığı alanları koru
            r.setdefault(k, d[k])
        return r
    except Exception as e:  # noqa: BLE001
        log("Editör denetimi yapılamadı, ilk senaryo kullanılıyor:", e)
        return d
