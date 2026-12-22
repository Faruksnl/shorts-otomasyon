"""Microsoft Edge TTS ile ücretsiz Türkçe seslendirme."""
import asyncio
import time
from pathlib import Path

import edge_tts

from .common import log, run
from .tr_text import numbers_to_words


async def _speak(text: str, voice: str, rate: str, dest: Path, pitch: str = "+0Hz"):
    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(dest))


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
        for attempt in range(3):
            try:
                asyncio.run(_speak(numbers_to_words(sc.get("say") or sc["text"]), voice, rate,
                                   dest, pitch))
                break
            except Exception as e:  # noqa: BLE001
                log(f"TTS hatası ({attempt+1}/3):", e)
                if attempt == 2:
                    raise
                time.sleep(5 * (attempt + 1))
        paths.append(dest)
    return paths
