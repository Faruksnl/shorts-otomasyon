"""Microsoft Edge TTS ile ücretsiz Türkçe seslendirme."""
import asyncio
from pathlib import Path

import edge_tts

from .common import log


async def _speak(text: str, voice: str, rate: str, dest: Path):
    await edge_tts.Communicate(text, voice, rate=rate).save(str(dest))


def synthesize(scenes: list, voice: str, rate: str, outdir: Path) -> list:
    outdir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, sc in enumerate(scenes):
        dest = outdir / f"voice_{i:02d}.mp3"
        for attempt in range(3):
            try:
                asyncio.run(_speak(sc["text"], voice, rate, dest))
                break
            except Exception as e:  # noqa: BLE001
                log(f"TTS hatası ({attempt+1}/3):", e)
                if attempt == 2:
                    raise
        paths.append(dest)
    return paths
