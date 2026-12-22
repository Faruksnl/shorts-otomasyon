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
