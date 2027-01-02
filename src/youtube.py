"""YouTube Data API v3 ile video yükleme (OAuth yenileme anahtarı ile)."""
import json
import time
from pathlib import Path

import requests

from .common import env, log

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"


def _access_token() -> str:
    r = requests.post(TOKEN_URL, timeout=60, data={
        "client_id": env("YT_CLIENT_ID"),
        "client_secret": env("YT_CLIENT_SECRET"),
        "refresh_token": env("YT_REFRESH_TOKEN"),
        "grant_type": "refresh_token",
    })
    if r.status_code != 200:
        raise RuntimeError(
            "YouTube erişim anahtarı alınamadı. Yenileme anahtarı süresi dolmuş olabilir "
            f"(OAuth uygulaması 'Testing' modundaysa 7 günde dolar). Yanıt: {r.text[:300]}")
    return r.json()["access_token"]


def upload(cfg: dict, video: Path, meta: dict) -> str:
    yc = cfg["youtube"]
    status = {"privacyStatus": yc.get("privacy", "public"),
              "selfDeclaredMadeForKids": bool(yc.get("made_for_kids", False))}
    if yc.get("contains_synthetic_media"):
        status["containsSyntheticMedia"] = True
    if meta.get("_publish_at"):
        # zamanlanmış yayın: YouTube, publishAt için videonun 'private' yüklenmesini şart koşar
        status["privacyStatus"] = "private"
        status["publishAt"] = meta["_publish_at"]
    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": meta["description"][:4900],
            "tags": meta.get("tags", [])[:15],
            "categoryId": str(yc.get("category_id", "27")),
            "defaultLanguage": "tr",
            "defaultAudioLanguage": "tr",
        },
        "status": status,
    }
    token = _access_token()
    size = video.stat().st_size
    headers = {"Authorization": f"Bearer {token}",
               "Content-Type": "application/json; charset=UTF-8",
               "X-Upload-Content-Type": "video/mp4",
               "X-Upload-Content-Length": str(size)}
    params = {"uploadType": "resumable", "part": "snippet,status"}
    r = requests.post(UPLOAD_URL, params=params, headers=headers,
                      data=json.dumps(body), timeout=60)
    if r.status_code == 400 and "containsSyntheticMedia" in status:
        status.pop("containsSyntheticMedia")
        r = requests.post(UPLOAD_URL, params=params, headers=headers,
                          data=json.dumps(body), timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Yükleme başlatılamadı: HTTP {r.status_code} {r.text[:500]}")
    session = r.headers["Location"]

    for attempt in range(5):
        try:
            with open(video, "rb") as f:
                up = requests.put(session, data=f, timeout=900,
                                  headers={"Authorization": f"Bearer {token}",
                                           "Content-Type": "video/mp4"})
            if up.status_code in (200, 201):
                vid = up.json()["id"]
                log("YouTube'a yüklendi:", vid)
                return vid
            log(f"Yükleme hatası HTTP {up.status_code}: {up.text[:300]}")
            if up.status_code < 500:
                break
        except requests.RequestException as e:
            log("Yükleme bağlantı hatası:", e)
        time.sleep(10 * (attempt + 1))
    raise RuntimeError("Video YouTube'a yüklenemedi")
