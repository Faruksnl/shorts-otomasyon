"""Konunun havasına uygun telifsiz müzik seçer.

Müzikler music/<ruh-hali>/ klasörlerine konur (mp3 / m4a / wav).
Bir parça atıf (attribution) istiyorsa, aynı isimle .txt dosyası koy;
içindeki metin video açıklamasına otomatik eklenir.
"""
import random
from pathlib import Path

from .common import ROOT

MUSIC_DIR = ROOT / "music"
MOODS = ["gizemli", "epik", "neseli", "duygusal", "sakin", "gerilimli", "enerjik", "ilham"]
EXTS = {".mp3", ".m4a", ".wav", ".ogg"}


def available_moods() -> list:
    found = [m for m in MOODS if any(p.suffix.lower() in EXTS
                                     for p in (MUSIC_DIR / m).glob("*"))]
    return found or MOODS


def pick(mood: str, rng: random.Random):
    """(dosya, atıf_metni) döner. Hiç müzik yoksa (None, None)."""
    mood = (mood or "").strip().lower().replace("ş", "s").replace("ı", "i").replace("ç", "c")
    candidates = [p for p in (MUSIC_DIR / mood).glob("*") if p.suffix.lower() in EXTS]
    if not candidates:
        candidates = [p for p in MUSIC_DIR.rglob("*") if p.suffix.lower() in EXTS]
    if not candidates:
        return None, None
    track = rng.choice(sorted(candidates))
    credit_file = track.with_suffix(".txt")
    credit = credit_file.read_text(encoding="utf-8").strip() if credit_file.exists() else None
    return track, credit
