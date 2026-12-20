"""Google Gemini (ücretsiz katman) ile fikir ve senaryo üretimi."""
import json
import re
import time

import requests

from .common import env, log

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
    return sorted(flash, key=lambda n: ("lite" in n, "preview" in n or "exp" in n), )


def _call(prompt: str, models: list, temperature: float = 0.9, _discovered: bool = False) -> str:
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
            return _call(prompt, extra[:3], temperature, _discovered=True)
    raise RuntimeError(f"Hiçbir Gemini modeli yanıt vermedi. Son hata: {last_err}")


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

Bugün için birbirinden farklı 2 Shorts video fikri öner. Her fikir 30-50 saniyede
anlatılabilecek, tek bir net bilgi/hikâye içermeli ve doğruluğu kontrol edilebilir olmalı.
Daha önce işlenen konuları TEKRARLAMA:
{recent}

Sadece şu JSON'u döndür:
{{"options": [
  {{"title": "kısa çarpıcı başlık (en fazla 70 karakter)", "pitch": "1 cümlelik özet"}},
  {{"title": "...", "pitch": "..."}}
]}}"""
    data = _json(_call(prompt, cfg["llm"]["models"]))
    return data["options"][:2]


def script(cfg: dict, topic: dict, moods: list) -> dict:
    ch, v = cfg["channel"], cfg["video"]
    words = int(v["target_seconds"] * 2.6)
    provider = cfg["visuals"]["provider"]
    if provider in ("pexels", "pixabay"):
        visual_rule = ("visual: stok video/fotoğraf sitesinde aranacak 2-4 kelimelik "
                       "İNGİLİZCE arama terimi (ör. 'ancient egypt pyramid', 'microscope lab')")
    else:
        visual_rule = ("visual: yapay zekâ görsel üreticisi için detaylı İNGİLİZCE prompt, "
                       "dikey kompozisyon, sinematik ışık, yazı/metin İÇERMESİN")
    prompt = f"""Sen YouTube Shorts senaristisin.
Kanal konusu: {ch['niche']}
Dil: {ch['language']}
Tarz: {ch['style']}
Video konusu: {topic['title']} - {topic['pitch']}

Tam {v['scenes']} sahnelik, toplam yaklaşık {words} kelimelik bir seslendirme metni yaz.
Her sahne tek bir kısa cümle (en fazla 20 kelime). 1. sahne izleyiciyi durduran bir kanca olsun,
son sahne yorum yapmaya veya takip etmeye teşvik etsin. Kesin olmayan bilgiyi kesinmiş gibi sunma.
{visual_rule}
music_mood: şu listeden videoya en uygun olan: {", ".join(moods)}

Sadece şu JSON'u döndür:
{{"title": "YouTube başlığı (en fazla 90 karakter, sonunda #Shorts)",
  "description": "2-3 cümlelik açıklama + 3-5 hashtag",
  "tags": ["etiket1", "etiket2", "..."],
  "music_mood": "...",
  "scenes": [{{"text": "seslendirilecek cümle", "visual": "..."}}]}}"""
    data = _json(_call(prompt, cfg["llm"]["models"], temperature=0.8))
    if "#shorts" not in data["title"].lower():
        data["title"] = (data["title"][:90] + " #Shorts").strip()
    data["title"] = data["title"][:100]
    return data
