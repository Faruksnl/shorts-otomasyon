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
        for attempt in range(3):
            try:
                r = requests.post(GROQ_API, timeout=120,
                                  headers={"Authorization": f"Bearer {key}"},
                                  json={"model": model, "temperature": temperature,
                                        "response_format": {"type": "json_object"},
                                        "messages": [
                                            {"role": "system",
                                             "content": "Yalnızca geçerli JSON döndür."},
                                            {"role": "user", "content": prompt}]})
                if r.status_code == 429 or r.status_code >= 500:
                    last_err = f"{model}: HTTP {r.status_code}"
                    time.sleep(10 * (attempt + 1))
                    continue
                if r.status_code != 200:
                    last_err = f"{model}: HTTP {r.status_code} {r.text[:300]}"
                    break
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
                x in m for x in ("whisper", "tts", "guard", "playai", "orpheus", "safeguard"))]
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


def topic_options(cfg: dict, history: list) -> list:
    ch = cfg["channel"]
    recent = "\n".join(f"- {t}" for t in history[-60:]) or "(henüz yok)"
    prompt = f"""Sen viral YouTube Shorts içerik stratejistisin.
Kanal konusu: {ch['niche']}
Dil: {ch['language']}
Hedef kitle: {ch['audience']}
Video formatı: {ch.get('structure') or DEFAULT_STRUCTURE}

Bugün için birbirinden farklı 2 Shorts video fikri öner. Her fikir 30-50 saniyede
anlatılabilecek, tek bir net bilgi/hikâye içermeli ve doğruluğu kontrol edilebilir olmalı.
Daha önce işlenen konuları TEKRARLAMA:
{recent}

Sadece şu JSON'u döndür:
{{"options": [
  {{"title": "kısa çarpıcı başlık (en fazla 70 karakter)", "pitch": "1 cümlelik özet"}},
  {{"title": "...", "pitch": "..."}}
]}}"""
    data = _json(_call(prompt, cfg["llm"]))
    return data["options"][:2]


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

Video tam olarak şu akışta olacak (toplam en fazla {v.get('max_seconds', 30)} saniye, yaklaşık 80 kelime):
1) story: 2-3 KISA cümlelik merak uyandıran hikâye girişi. Hikâye TEK bir olay/rekor/kişi
   etrafında dönmeli, her cümle bir öncekinin devamı olmalı (kopuk, genel cümleler yok).
   Bağlamı kur, gerilimi artır, son cümle cevabı vermeden soruya bağlansın. Örnek: "Dünya Kupası, herkesin dört yılda bir
   heyecanla beklediği turnuva." / "Tarihe geçen isimleri biliyor musun?" /
   "Bu isimlerden biri öyle bir şey yaptı ki, rekoru hâlâ kırılamadı."
2) question: hikâyeye bağlı tek, net soru (şıklara "A/B/C" diye atıf yapma) (seslendirme). question_screen: ekranda yazacak kısa
   hâli (en fazla 55 karakter).
3) options: 3 seçenek. Her biri için:
   - name: ekranda yazacak kısa isim (en fazla 22 karakter), ör. "Mauro Icardi"
   - intro: seslendirmede ismin ÖNÜNDE okunacak kısa, renkli betimleme (3-7 kelime), ör.
     "özel hayatıyla gündeme gelen", "Karpatların Maradonası", "bin gol rekorunu kıran efsane".
     Betimleme cevabı ele vermemeli, ama izleyiciyi gülümsetmeli/merakta bırakmalı.
   Biri kesin doğru, diğerleri inandırıcı olsun.
4) (sayaç kod tarafından eklenir)
5) answer_index: doğru seçeneğin sırası (0, 1 veya 2).
6) fact: cevapla ilgili 1 kısa ilginç bilgi + "Bildin mi? Yorumlara yaz!" (en fazla 18 kelime).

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

music_mood: şu listeden en uygunu: {", ".join(moods)}

Sadece şu JSON'u döndür:
{{"title": "Merak uyandıran YouTube başlığı, soru şeklinde (en fazla 90 karakter, sonunda #Shorts)",
  "description": "1-2 cümle + 3-5 hashtag (#futbol #quiz ...)",
  "tags": ["futbol", "quiz", "..."],
  "music_mood": "...",
  "story": [{{"text": "...", "prompt": "...", "search": "..."}}],
  "question": "...", "question_screen": "...",
  "question_visual": {{"prompt": "...", "search": "..."}},
  "options": [{{"name": "...", "intro": "..."}}, {{"name": "...", "intro": "..."}}, {{"name": "...", "intro": "..."}}],
  "answer_index": 0,
  "fact": "...",
  "fact_visual": {{"prompt": "...", "search": "..."}},
  "pronunciations": {{"Yabancı İsim": "Türkçe okunuşu"}}}}"""
    d = _json(_call(prompt, cfg["llm"], temperature=0.8))
    if cfg["llm"].get("review", True):
        d = review_quiz(cfg, topic, d)
    nums = ["1", "2", "3"]
    spoken = ["Bir", "İki", "Üç"]
    raw = d["options"][:3]
    opts = [(o.get("name") if isinstance(o, dict) else str(o)).strip() for o in raw]
    intros = [(o.get("intro") or "").strip() if isinstance(o, dict) else "" for o in raw]
    ai = int(d.get("answer_index", 0))
    ai = ai if 0 <= ai < len(opts) else 0
    qv, fv = d.get("question_visual", {}), d.get("fact_visual", {})
    scenes = [dict(kind="story", text=s["text"], prompt=s.get("prompt"), search=s.get("search"))
              for s in d["story"][:3]]
    qi = len(scenes)
    scenes.append(dict(kind="question", text=d["question"],
                       screen=d.get("question_screen") or d["question"],
                       prompt=qv.get("prompt"), search=qv.get("search")))
    scenes.append(dict(kind="options",
                       text=" ".join(f"{spoken[i]}: {intros[i]} {o}.".replace("  ", " ")
                                     for i, o in enumerate(opts)),
                       options=[f"{nums[i]}) {o}" for i, o in enumerate(opts)],
                       screen=d.get("question_screen") or d["question"], same_visual=qi))
    scenes.append(dict(kind="think", text="", options=scenes[-1]["options"],
                       screen=scenes[-1]["screen"], same_visual=qi,
                       banner=ch.get("think_text", "Düşünmek için 2 saniyen var!")))
    scenes.append(dict(kind="countdown", text="", options=scenes[-1]["options"],
                       screen=scenes[-1]["screen"], same_visual=qi))
    scenes.append(dict(kind="answer", text=f"Doğru cevap {spoken[ai].lower()}: {opts[ai]}!",
                       answer=f"{nums[ai]}) {opts[ai]}", prompt=fv.get("prompt"),
                       search=fv.get("search")))
    scenes.append(dict(kind="fact", text=d["fact"], same_visual=len(scenes) - 1))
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


def review_quiz(cfg: dict, topic: dict, d: dict) -> dict:
    """İkinci bir yapay zekâ çağrısıyla senaryoyu editör gibi denetler ve düzeltir:
    hikâye akışı, soru-cevap doğruluğu, belirsiz bilgiler, Türkçe akıcılık."""
    ch = cfg["channel"]
    prompt = f"""Sen titiz bir futbol editörü ve Türkçe metin yazarısın. Aşağıdaki YouTube Shorts
quiz senaryosunu denetle ve gerekiyorsa DÜZELT.

Kanal: {ch['niche']}
Konu: {topic['title']}

Kontrol listesi:
1. HİKÂYE AKIŞI: story cümleleri tek bir olay/kişi/rekor etrafında, birbirine mantıklı
   bağlanan akıcı bir anlatı mı? Her cümle bir öncekinin devamı olmalı, konudan kopuk,
   genel geçer veya birbirinden alakasız cümleler OLMAMALI. Son story cümlesi soruya doğal
   bir merakla geçmeli ("...öyle bir şey yaptı ki"). Gerekirse hikâyeyi baştan yaz.
2. DOĞRULUK: Tüm bilgiler (isim, yıl, sayı, rekor) gerçekten doğru ve iyi bilinen
   bilgiler mi? "söyleniyor", "iddia ediliyor", "olabilir" gibi belirsiz ifadeler OLMAMALI.
   Emin olmadığın bir bilgi varsa onu çıkar ya da kesin bildiğin bir bilgiyle değiştir.
   Soru şüpheliyse soruyu kesin cevaplı başka bir soruyla değiştir.
3. SORU-CEVAP: Sorunun tek bir doğru cevabı olmalı ve answer_index o seçeneği göstermeli.
   Diğer seçenekler yanlış ama inandırıcı olmalı. intro betimlemeleri cevabı ele vermemeli.
4. TÜRKÇE: Doğal, akıcı, konuşma diline uygun, kısa cümleler. Çeviri kokan ifade olmasın.
5. pronunciations: metindeki tüm yabancı isimler için Türkçe okunuş eksiksiz olsun.

Senaryo:
{json.dumps(d, ensure_ascii=False)}

Düzeltilmiş senaryoyu AYNI JSON şemasıyla döndür ve sonuna "review_notes" alanında
yaptığın değişiklikleri kısaca yaz (değişiklik yoksa "değişiklik yok")."""
    try:
        r = _json(_call(prompt, cfg["llm"], temperature=0.3))
        if not REVIEW_KEYS.issubset(r) or len(r.get("options", [])) < 3 \
                or not r.get("story"):
            log("Editör yanıtı eksik, ilk senaryo kullanılıyor.")
            return d
        log("Editör notları:", r.get("review_notes", "-"))
        for k in d:  # editörün atladığı alanları koru
            r.setdefault(k, d[k])
        return r
    except Exception as e:  # noqa: BLE001
        log("Editör denetimi yapılamadı, ilk senaryo kullanılıyor:", e)
        return d
