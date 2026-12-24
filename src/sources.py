"""Güncel futbol haberleri ve "tarihte bugün" olayları (ücretsiz, anahtarsız kaynaklar).
Konu önerilerini yapay zekânın eski bilgisine değil gerçek ve güncel kaynaklara dayandırır."""
import datetime as dt
import email.utils
import xml.etree.ElementTree as ET

import requests

from .common import log

UA = {"User-Agent": "shorts-otomasyon/1.0 (https://github.com/Faruksnl/shorts-otomasyon)"}

FEEDS = [
    "https://news.google.com/rss/search?q=futbol+when:3d&hl=tr&gl=TR&ceid=TR:tr",
    "https://news.google.com/rss/search?q=s%C3%BCper+lig+when:3d&hl=tr&gl=TR&ceid=TR:tr",
    "https://feeds.bbci.co.uk/sport/football/rss.xml",
]
FOOTBALL_WORDS = ("football", "footballer", "fifa", "uefa", "world cup", "soccer", "goal",
                  "league", "premier league", "olympic football")


def news(max_items: int = 30, max_age_days: int = 4) -> list:
    now = dt.datetime.now(dt.timezone.utc)
    seen, out = set(), []
    for url in FEEDS:
        try:
            r = requests.get(url, headers=UA, timeout=20)
            r.raise_for_status()
            root = ET.fromstring(r.content)
        except Exception as e:  # noqa: BLE001
            log("Haber kaynağı okunamadı:", url.split("/")[2], e)
            continue
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            desc = (it.findtext("description") or "").strip()
            if not title or title.lower() in seen:
                continue
            try:
                when = email.utils.parsedate_to_datetime(it.findtext("pubDate"))
                if (now - when).days > max_age_days:
                    continue
            except Exception:  # noqa: BLE001
                pass
            seen.add(title.lower())
            text = title if "<" in desc or not desc else f"{title}: {desc[:200]}"
            out.append(text)
    log(f"Güncel haber başlığı: {len(out)}")
    return out[:max_items]


def on_this_day(date: dt.date | None = None, max_items: int = 15) -> list:
    date = date or dt.date.today()
    url = (f"https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/all/"
           f"{date.month:02d}/{date.day:02d}")
    try:
        data = requests.get(url, headers=UA, timeout=25).json()
    except Exception as e:  # noqa: BLE001
        log("Tarihte bugün okunamadı:", e)
        return []
    out = []
    for key in ("events", "births", "deaths", "selected"):
        for ev in data.get(key, []):
            pages = " ".join(p.get("extract", "")[:300] for p in ev.get("pages", [])[:2])
            blob = (ev.get("text", "") + " " + pages).lower()
            if any(w in blob for w in FOOTBALL_WORDS):
                label = {"births": "doğdu", "deaths": "öldü"}.get(key, "olay")
                out.append(f"{ev.get('year')} ({label}): {ev.get('text', '')}")
    log(f"Tarihte bugün futbol olayı: {len(out)}")
    return out[:max_items]
