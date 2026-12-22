"""Microsoft Edge TTS ile ücretsiz Türkçe seslendirme."""
import asyncio
import re
import time
from pathlib import Path

import edge_tts

from .common import log, run
from .tr_text import numbers_to_words


async def _speak(text: str, voice: str, rate: str, dest: Path, pitch: str = "+0Hz"):
    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(dest))


_REPL = {"\u2011": "-", "\u2010": "-", "\u2013": ", ", "\u2014": ", ", "\u2019": "'",
         "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u2026": "...", "\u00a0": " ",
         "\u202f": " ", "\u200b": "", "«": '"', "»": '"'}


def clean_for_tts(text: str) -> str:
    """Seslendirme servisini bozabilen özel karakterleri sadeleştirir, emojileri atar."""
    for k, v in _REPL.items():
        text = text.replace(k, v)
    text = "".join(ch for ch in text if ch.isalnum() or ch.isspace() or ch in ".,!?;:'\"-()%")
    return re.sub(r"\s+", " ", text).strip()


def synthesize_with_fallback(scenes: list, voices: list, rate: str, outdir: Path,
                             pitch: str = "+0Hz"):
    """Önce ana sesi dener; servis o sesi vermezse tüm videoyu sıradaki sesle okutur
    (bir videoda sesler karışmasın diye). (dosyalar, kullanılan_ses) döner."""
    last = None
    for v in voices:
        try:
            return synthesize(scenes, v, rate, outdir, pitch), v
        except Exception as e:  # noqa: BLE001
            log(f"{v} sesi kullanılamadı, sıradaki ses deneniyor:", e)
            last = e
    raise RuntimeError(f"Hiçbir ses çalışmadı: {last}")


def countdown_beeps(dest: Path, seconds: int = 3):
    """3-2-1 sayacı için her saniye kısa bir 'bip' sesi (son saniye daha tiz)."""
    expr = r"0.35*sin(2*PI*(880+440*gte(t\,2))*t)*lt(mod(t\,1)\,0.12)"
    run(["ffmpeg", "-y", "-f", "lavfi", "-i",
         f"aevalsrc={expr}:s=44100:d={seconds + 0.2}", "-ac", "2", dest])


def synthesize(scenes: list, voice: str, rate: str, outdir: Path, pitch: str = "+0Hz") -> list:
    outdir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, sc in enumerate(scenes):
        dest = outdir / f"voice_{i:02d}.mp3"
        if sc.get("kind") == "countdown":
            countdown_beeps(dest)
            paths.append(dest)
            continue
        if sc.get("kind") == "think":
            run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                 "-t", str(sc.get("seconds", 2)), dest])
            paths.append(dest)
            continue
        text = clean_for_tts(numbers_to_words(sc.get("say") or sc["text"]))
        marker = dest.with_suffix(".txt")
        key = f"{voice}|{rate}|{pitch}|{text}"
        if dest.exists() and dest.stat().st_size > 1000 and marker.exists() \
                and marker.read_text(encoding="utf-8") == key:
            paths.append(dest)  # aynı metin daha önce seslendirilmiş, tekrar isteme
            continue
        time.sleep(1.5)  # servisi art arda isteklerle zorlamamak için
        delays = [5, 10, 20, 30]
        for attempt in range(len(delays) + 1):
            try:
                asyncio.run(_speak(text, voice, rate, dest, pitch))
                if not dest.exists() or dest.stat().st_size < 1000:
                    raise RuntimeError("Boş ses dosyası döndü")
                marker.write_text(key, encoding="utf-8")
                break
            except Exception as e:  # noqa: BLE001
                log(f"TTS hatası [{voice}] ({attempt + 1}/{len(delays) + 1}):", e)
                if attempt == len(delays):
                    raise
                time.sleep(delays[attempt])
        paths.append(dest)
    return paths
