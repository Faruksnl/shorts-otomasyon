"""Wikimedia Commons'ta serbest lisanslı futbol videosu araması (rapor için)."""
import re
import requests
UA = {"User-Agent": "shorts-otomasyon/1.0 (https://github.com/Faruksnl/shorts-otomasyon)"}
API = "https://commons.wikimedia.org/w/api.php"
for q in ["football match", "Galatasaray", "Fenerbahçe", "Beşiktaş", "Turkey national football team",
          "Real Madrid", "Arda Güler", "Süper Lig", "UEFA Champions League", "FIFA World Cup 2018",
          "FIFA World Cup 2022", "Euro 2024", "goal football", "Lionel Messi", "Cristiano Ronaldo"]:
    r = requests.get(API, headers=UA, timeout=30, params={
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{q} filetype:video", "gsrnamespace": 6, "gsrlimit": 50,
        "prop": "imageinfo", "iiprop": "url|size|extmetadata"})
    pages = list(r.json().get("query", {}).get("pages", {}).values())
    print(f"\n### {q}: {len(pages)} video")
    for p in pages[:6]:
        ii = (p.get("imageinfo") or [{}])[0]
        m = ii.get("extmetadata", {})
        clean = lambda k: re.sub("<[^>]+>", "", m.get(k, {}).get("value", "")).strip()[:70]  # noqa: E731
        print(f"- {p['title'][5:90]} | {clean('LicenseShortName')} | {clean('Artist')} | "
              f"{ii.get('width')}x{ii.get('height')} {float(ii.get('duration') or 0):.0f}s")
