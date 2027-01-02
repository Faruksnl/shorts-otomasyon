"""Sahne görsellerini ücretsiz kaynaklardan getirir.

Sağlayıcılar:
  pixabay     - Ücretsiz stok video/fotoğraf (PIXABAY_API_KEY)
  pexels      - Ücretsiz stok video/fotoğraf (PEXELS_API_KEY)
  cloudflare  - Workers AI FLUX ile yapay zekâ görseli (CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN)
  pollinations- Pollinations yapay zekâ görseli (POLLINATIONS_API_KEY)
Hepsi başarısız olursa sade bir renk geçişli arka plan kullanılır.
"""
import base64
import random
import time
import urllib.parse
from pathlib import Path

import requests
from PIL import Image, ImageDraw

from .common import env, log


def _download(url: str, dest: Path, headers=None) -> Path:
    with requests.get(url, headers=headers, stream=True, timeout=180) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    return dest


class Pexels:
    def __init__(self, media: str, rng: random.Random):
        self.key = env("PEXELS_API_KEY")
        self.media = media
        self.rng = rng
        self.used = set(used)  # önceki videolarda kullanılan klipler tekrar kullanılmaz

    def _search(self, kind: str, query: str):
        url = ("https://api.pexels.com/videos/search" if kind == "video"
               else "https://api.pexels.com/v1/search")
        r = requests.get(url, headers={"Authorization": self.key}, timeout=60,
                         params={"query": query, "orientation": "portrait",
                                 "per_page": 15, "size": "medium"})
        r.raise_for_status()
        return r.json().get("videos" if kind == "video" else "photos", [])

    def fetch(self, query: str, dest: Path):
        kinds = ["video", "photo"] if self.media == "video" else ["photo"]
        for kind in kinds:
            for q in (query, " ".join(query.split()[:2])):
                items = [i for i in self._search(kind, q) if i["id"] not in self.used]
                if kind == "video":
                    items = [i for i in items if 3 <= i.get("duration", 0) <= 60]
                if not items:
                    continue
                item = self.rng.choice(items[:8])
                self.used.add(item["id"])
                NEW_STOCK.append(item["id"])
                if kind == "video":
                    files = [f for f in item["video_files"]
                             if f.get("height") and f.get("width")
                             and f["height"] > f["width"] and f["height"] >= 1280]
                    if not files:
                        continue
                    best = min(files, key=lambda f: abs(f["height"] - 1920))
                    return "video", _download(best["link"], dest.with_suffix(".mp4"))
                return "image", _download(item["src"]["portrait"] if "portrait" in item["src"]
                                          else item["src"]["large2x"], dest.with_suffix(".jpg"))
        raise RuntimeError(f"Pexels'te sonuç yok: {query}")


class Pixabay:
    """Pixabay ücretsiz stok video/fotoğraf (PIXABAY_API_KEY)."""

    def __init__(self, media: str, rng: random.Random, required=(), banned=(), used=()):
        self.key = env("PIXABAY_API_KEY")
        self.required = {w.lower() for w in required}
        self.banned = {w.lower() for w in banned}
        self.media = media
        self.rng = rng
        self.used = set(used)  # önceki videolarda kullanılan klipler tekrar kullanılmaz

    def _search(self, kind: str, query: str):
        url = "https://pixabay.com/api/videos/" if kind == "video" else "https://pixabay.com/api/"
        params = {"key": self.key, "q": query[:100], "per_page": 20, "safesearch": "true",
                  "order": "popular"}
        if kind == "photo":
            params.update(image_type="photo", orientation="vertical")
        r = requests.get(url, params=params, timeout=60)
        r.raise_for_status()
        return r.json().get("hits", [])

    def _relevant(self, item: dict, query: str) -> bool:
        """Klibin etiketleri hem aranan kelimelerden birini hem de (tanımlıysa) kanalın
        zorunlu konu kelimelerinden birini içermeli. Alakasız klip kesinlikle kullanılmaz."""
        tags = {t.strip().lower() for t in item.get("tags", "").split(",")}
        words = set(" ".join(tags).split())
        q_words = {w.lower() for w in query.split() if len(w) > 2}
        if q_words and not (q_words & words):
            return False
        if self.required and not (self.required & words):
            return False
        if self.banned & words:
            return False
        return True

    def fetch(self, query: str, dest: Path):
        kinds = ["video", "photo"] if self.media == "video" else ["photo"]
        for kind in kinds:
            for q in (query, " ".join(query.split()[:2])):
                items = [i for i in self._search(kind, q)
                         if i["id"] not in self.used and self._relevant(i, q)]
                if kind == "video":
                    items = [i for i in items if 3 <= i.get("duration", 0) <= 60]
                    # dikey klip varsa sadece onlardan seç
                    vertical = [i for i in items if i["videos"]["medium"]["height"]
                                > i["videos"]["medium"]["width"]]
                    items = vertical or items
                if not items:
                    continue
                item = self.rng.choice(items[:12])
                self.used.add(item["id"])
                NEW_STOCK.append(item["id"])
                if kind == "video":
                    v = item["videos"]
                    best = next((v[k] for k in ("large", "medium", "small")
                                 if v.get(k, {}).get("url")), None)
                    if not best:
                        continue
                    return "video", _download(best["url"], dest.with_suffix(".mp4"))
                return "image", _download(item["largeImageURL"], dest.with_suffix(".jpg"))
        raise RuntimeError(f"Pixabay'de sonuç yok: {query}")


class Cloudflare:
    MODEL = "@cf/black-forest-labs/flux-1-schnell"

    def __init__(self, rng: random.Random):
        self.account = env("CLOUDFLARE_ACCOUNT_ID")
        self.token = env("CLOUDFLARE_API_TOKEN")
        self.rng = rng

    def fetch(self, prompt: str, dest: Path):
        url = f"https://api.cloudflare.com/client/v4/accounts/{self.account}/ai/run/{self.MODEL}"
        r = requests.post(url, headers={"Authorization": f"Bearer {self.token}"}, timeout=180,
                          json={"prompt": prompt + ", subject centered, photorealistic, "
                                          "cinematic lighting, no text, no watermark",
                                "steps": 6})
        if r.status_code != 200:
            raise RuntimeError(f"Cloudflare HTTP {r.status_code}: {r.text[:300]}")
        img = base64.b64decode(r.json()["result"]["image"])
        dest = dest.with_suffix(".jpg")
        dest.write_bytes(img)
        return "image", dest


class Pollinations:
    def __init__(self, rng: random.Random):
        self.key = env("POLLINATIONS_API_KEY")
        self.rng = rng

    def fetch(self, prompt: str, dest: Path):
        q = urllib.parse.quote(prompt + ", vertical composition, no text")
        url = (f"https://gen.pollinations.ai/image/{q}?width=1080&height=1920"
               f"&seed={self.rng.randint(1, 10**9)}&nologo=true")
        return "image", _download(url, dest.with_suffix(".jpg"),
                                  headers={"Authorization": f"Bearer {self.key}"})


def placeholder(dest: Path, w: int, h: int, rng: random.Random):
    """Hiçbir kaynak çalışmazsa renk geçişli arka plan üretir."""
    c1 = tuple(rng.randint(10, 80) for _ in range(3))
    c2 = tuple(rng.randint(80, 180) for _ in range(3))
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(c1, c2)))
    dest = dest.with_suffix(".jpg")
    img.save(dest, quality=92)
    return "image", dest


NEW_STOCK = []  # bu videoda kullanılan stok klip id'leri (sonraki videolarda tekrar edilmez)
CREDITS = []  # bu videoda kullanılan Wikimedia Commons fotoğraflarının atıfları
_FREE = ("cc by", "cc-by", "cc0", "public domain", "pd", "cc by-sa", "cc-by-sa", "attribution")


class Commons:
    """Wikimedia Commons'tan gerçek, ücretsiz lisanslı (CC/kamu malı) fotoğraflar.
    Gerçek oyuncu/stadyum/maç fotoğrafı sağlar; her video açıklamasına atıf eklenir."""
    API = "https://commons.wikimedia.org/w/api.php"
    UA = {"User-Agent": "shorts-otomasyon/1.0 (https://github.com/Faruksnl/shorts-otomasyon)"}

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.used = set()

    def _wiki_image(self, query: str):
        """Kişinin/kulübün Wikipedia sayfasındaki ana (infobox) fotoğrafı: en güvenilir yol.
        pilicense=free ile sadece özgür lisanslı görseller döner."""
        r = requests.get("https://en.wikipedia.org/w/api.php", headers=self.UA, timeout=30, params={
            "action": "query", "format": "json", "generator": "search", "gsrsearch": query,
            "gsrlimit": 3, "prop": "pageimages", "piprop": "name", "pilicense": "free"})
        r.raise_for_status()
        pages = sorted(r.json().get("query", {}).get("pages", {}).values(),
                       key=lambda p: p.get("index", 99))
        for p in pages:
            name = p.get("pageimage")
            if name and not name.lower().endswith(".svg"):
                return "File:" + name
        return None

    def _imageinfo(self, title: str) -> dict:
        r = requests.get(self.API, headers=self.UA, timeout=30, params={
            "action": "query", "format": "json", "titles": title, "prop": "imageinfo",
            "iiprop": "url|size|extmetadata", "iiurlwidth": 1280})
        r.raise_for_status()
        page = next(iter(r.json().get("query", {}).get("pages", {}).values()), {})
        return (page.get("imageinfo") or [{}])[0]

    def _save(self, title: str, ii: dict, dest: Path):
        import re
        meta = ii.get("extmetadata", {})
        lic = re.sub("<[^>]+>", "", meta.get("LicenseShortName", {}).get("value", "")).strip()
        url = ii.get("thumburl") or ii.get("url")
        out = dest.with_suffix(".jpg")
        data = requests.get(url, headers=self.UA, timeout=60)
        data.raise_for_status()
        out.write_bytes(data.content)
        artist = re.sub("<[^>]+>", "", meta.get("Artist", {}).get("value", "")).strip() or "Bilinmiyor"
        self.used.add(title)
        CREDITS.append(f"{title.removeprefix('File:')} - {artist[:60]} ({lic or 'serbest lisans'}), Wikimedia Commons")
        return "image", out

    def fetch(self, query: str, dest: Path):
        import re
        try:
            title = self._wiki_image(query)
            if title and title not in self.used:
                ii = self._imageinfo(title)
                if ii.get("url"):
                    return self._save(title, ii, dest)
        except Exception as e:  # noqa: BLE001
            log("Wikipedia fotoğrafı alınamadı:", query, e)
        r = requests.get(self.API, headers=self.UA, timeout=30, params={
            "action": "query", "format": "json", "generator": "search",
            "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": 15,
            "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 1280})
        r.raise_for_status()
        pages = sorted(r.json().get("query", {}).get("pages", {}).values(),
                       key=lambda p: p.get("index", 99))
        words = [w.lower() for w in query.split() if len(w) > 3]
        for p in pages:
            title = p.get("title", "")
            ii = (p.get("imageinfo") or [{}])[0]
            meta = ii.get("extmetadata", {})
            lic = re.sub("<[^>]+>", "", meta.get("LicenseShortName", {}).get("value", "")).strip()
            low = title.lower()
            if title in self.used or any(b in low for b in ("logo", "crest", "badge", "kit", "map")):
                continue
            if lic and not any(f in lic.lower() for f in _FREE):
                continue
            if ii.get("width", 0) < 700 or ii.get("height", 0) < 500:
                continue
            if words and not any(w in low or w in meta.get("ImageDescription", {}).get("value", "").lower()
                                 for w in words):
                continue
            return self._save(title, ii, dest)
        raise RuntimeError(f"Commons'ta uygun lisanslı fotoğraf yok: {query}")


class Footage:
    """Sahibinin yeniden kullanıma açtığı GERÇEK maç görüntüleri (Wikimedia Commons).
    Sadece güvenilir yükleyiciler: yayın hakkı sahibi kurumlar (ör. beIN SPORTS Türkiye'nin
    CC BY lisanslı 'Haftanın En İyi Golü' klipleri) ya da tribünden kendi çekimi ('Own work')."""
    API = Commons.API
    UA = Commons.UA

    def __init__(self, rng, trusted, queries, used=()):
        self.rng, self.trusted, self.queries = rng, [t.lower() for t in trusted], queries
        self.used = set(used)

    def candidates(self):
        import re
        out = []
        for q in self.queries:
            r = requests.get(self.API, headers=self.UA, timeout=30, params={
                "action": "query", "format": "json", "generator": "search",
                "gsrsearch": f"{q} filetype:video", "gsrnamespace": 6, "gsrlimit": 50,
                "prop": "imageinfo", "iiprop": "url|size|extmetadata"})
            for p in r.json().get("query", {}).get("pages", {}).values():
                ii = (p.get("imageinfo") or [{}])[0]
                m = ii.get("extmetadata", {})
                clean = lambda k: re.sub("<[^>]+>", "", m.get(k, {}).get("value", "")).strip()  # noqa: E731
                lic, artist, credit = clean("LicenseShortName"), clean("Artist"), clean("Credit")
                if not any(f in lic.lower() for f in _FREE):
                    continue
                if not (any(t in artist.lower() for t in self.trusted) or "own work" in credit.lower()):
                    continue  # hak sahibi olduğu doğrulanamayan yeniden yüklemeler kullanılmaz
                dur = float(ii.get("duration") or 0)
                if ii.get("width", 0) < 640 or not 6 <= dur <= 300 or p["title"] in self.used:
                    continue
                out.append((p["title"], ii["url"], lic, artist))
        return out

    def fetch(self, dest: Path):
        cands = self.candidates() or (time.sleep(3) or self.candidates())
        if not cands:
            raise RuntimeError("Uygun lisanslı maç görüntüsü bulunamadı")
        title, url, lic, artist = self.rng.choice(cands)
        out = dest.with_suffix(Path(urllib.parse.urlparse(url).path).suffix or ".webm")
        data = requests.get(url, headers=self.UA, timeout=180)
        data.raise_for_status()
        out.write_bytes(data.content)
        NEW_STOCK.append(title)
        CREDITS.append(f"Video: {title.removeprefix('File:')} - {artist[:50]} ({lic}), Wikimedia Commons")
        return "video", out


def _query(src, sc: dict, attempt: int) -> str:
    """AI kaynaklarına detaylı prompt, stok sitelere kısa arama terimi verilir."""
    if isinstance(src, (Cloudflare, Pollinations)):
        return sc.get("prompt") or sc.get("visual") or sc["search"]
    if attempt == 0:
        return sc.get("search") or sc.get("visual")
    return sc.get("search_alt") or sc.get("search") or sc.get("visual")


def fetch_all(cfg: dict, scenes: list, outdir: Path, seed: int, used_stock=()) -> list:
    outdir.mkdir(parents=True, exist_ok=True)
    CREDITS.clear()
    NEW_STOCK.clear()
    rng = random.Random(seed)
    vc = cfg["visuals"]
    media = vc.get("stock_media", vc.get("pexels_media", "video"))

    def make(name):
        try:
            if name == "pixabay":
                return Pixabay(media, rng, vc.get("stock_required_tags", []),
                               vc.get("stock_banned_tags", []), used_stock)
            if name == "commons":
                return Commons(rng)
            if name == "pexels":
                return Pexels(media, rng)
            if name == "cloudflare":
                return Cloudflare(rng)
            if name == "pollinations":
                return Pollinations(rng)
            raise ValueError(f"Bilinmeyen görsel sağlayıcı: {name}")
        except SystemExit as e:
            log(f"Görsel sağlayıcı '{name}' kullanılamıyor:", e)
            return None

    sources = [s for s in (make(vc["provider"]),
                           make(vc["fallback"]) if vc.get("fallback") else None) if s]

    commons = make("commons") if vc.get("real_photos", True) else None
    fc = vc.get("footage") or {}
    footage = Footage(rng, fc.get("trusted_authors", []), fc.get("queries", []), used_stock) \
        if fc.get("enabled") else None
    footage_kinds = set(fc.get("scene_kinds", ["question"]))
    # Bu sahne türlerinde önce hareketli stok klip denenir (ör. hikâye sahneleri)
    stock_first = set(vc.get("stock_first_kinds", []))
    results = []
    for i, sc in enumerate(scenes):
        dest = outdir / f"scene_{i:02d}"
        if sc.get("same_visual") is not None and sc["same_visual"] < len(results):
            results.append(results[sc["same_visual"]])
            log(f"Sahne {i+1}: önceki görsel kullanılıyor")
            continue
        item = None
        # soru kartı sahnesinin arka planı: izinli gerçek maç görüntüsü
        if footage and sc.get("kind") in footage_kinds:
            try:
                item = footage.fetch(dest)
            except Exception as e:  # noqa: BLE001
                log(f"Sahne {i+1} maç görüntüsü alınamadı:", e)
        # gerçek fotoğraf istenen sahnelerde önce Wikimedia Commons denenir
        if not item and sc.get("photo") and commons:
            for q in [sc["photo"]] + ([" ".join(sc["photo"].split()[:2])] if len(sc["photo"].split()) > 2 else []):
                try:
                    item = commons.fetch(q, dest)
                    break
                except Exception as e:  # noqa: BLE001
                    log(f"Sahne {i+1} gerçek fotoğraf bulunamadı:", e)
        order = sources
        if stock_first and sc.get("kind") in stock_first:
            order = sorted(sources, key=lambda x: not isinstance(x, (Pixabay, Pexels)))
        for src in ([] if item else order):
            for attempt in range(2):
                try:
                    item = src.fetch(_query(src, sc, attempt), dest)
                    break
                except Exception as e:  # noqa: BLE001
                    log(f"Sahne {i+1} görseli alınamadı ({type(src).__name__}, {attempt+1}/2):", e)
                    time.sleep(3 * (attempt + 1))
            if item:
                break
        if not item:
            item = placeholder(dest, cfg["video"]["width"], cfg["video"]["height"], rng)
        log(f"Sahne {i+1}: {item[0]} {item[1].name}")
        results.append(item)
    return results
