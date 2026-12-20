"""Ortak yardımcılar: ayarlar, ortam değişkenleri, ffmpeg çağrıları."""
import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "work"


def load_config() -> dict:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def env(name: str, required: bool = True) -> str:
    val = os.environ.get(name, "").strip()
    if required and not val:
        sys.exit(f"Eksik ortam değişkeni / GitHub secret: {name}")
    return val


def log(*args):
    print(*args, flush=True)


def run(cmd: list, **kw):
    """Komutu çalıştırır, hata olursa çıktıyı göstererek durur."""
    res = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if res.returncode != 0:
        log("KOMUT HATASI:", " ".join(map(str, cmd)))
        log(res.stderr[-3000:])
        raise RuntimeError(f"Komut başarısız: {cmd[0]}")
    return res.stdout


def media_duration(path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", path])
    return float(out.strip())


def read_json(path: Path, default):
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
