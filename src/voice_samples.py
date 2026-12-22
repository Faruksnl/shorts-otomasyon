"""Farklı ücretsiz sesleri aynı metinle okutup Telegram'a örnek olarak gönderir.
Çalıştırma: python -m src.voice_samples"""
import asyncio
import time
from pathlib import Path

from .common import WORK, log
from .telegram import Bot
from .tts import _speak

TEXT = ("Dünya Kupası, herkesin dört yılda bir heyecanla beklediği turnuva. "
        "Tarihe geçen isimleri biliyor musun? Bu isimlerden biri öyle bir şey yaptı ki, "
        "rekoru tam altmış yıldır kırılamadı. Peki kim? Bir: Jüst Fonten. İki: Miroslav Kloze. "
        "Üç: Pele. Üç, iki, bir! Doğru cevap bir: Jüst Fonten!")

VOICES = [
    ("1", "en-US-AndrewMultilingualNeural", "+0%", "+0Hz", "Andrew (normal hız)"),
    ("2", "en-US-AndrewMultilingualNeural", "+8%", "+0Hz", "Andrew (biraz hızlı)"),
    ("3", "en-US-AvaMultilingualNeural", "-8%", "+0Hz", "Ava (yavaşlatılmış)"),
    ("4", "en-US-AvaMultilingualNeural", "-4%", "-2Hz", "Ava (hafif yavaş, biraz yumuşak)"),
    ("5", "en-US-EmmaMultilingualNeural", "+6%", "+0Hz", "Emma (biraz hızlandırılmış)"),
    ("6", "en-US-BrianMultilingualNeural", "+10%", "+0Hz", "Brian (hızlandırılmış)"),
]


def main():
    bot = Bot()
    out = WORK / "voice_samples"
    out.mkdir(parents=True, exist_ok=True)
    bot.send("🎙 <b>Ses örnekleri</b> geliyor. Hepsi aynı metni okuyor. "
             "Beğendiğinin numarasını Claude'a yazman yeterli.")
    for num, voice, rate, pitch, label in VOICES:
        dest = out / f"ses_{num}.mp3"
        ok = False
        for attempt in range(3):
            try:
                asyncio.run(_speak(TEXT, voice, rate, dest, pitch))
                ok = True
                break
            except Exception as e:  # noqa: BLE001
                log(f"{voice} başarısız ({attempt+1}/3):", e)
                time.sleep(5 * (attempt + 1))
        if not ok:
            bot.send(f"{num}) {label}: bu ses şu an çalışmadı, atlıyorum.")
            continue
        with open(dest, "rb") as f:
            bot._req("sendAudio", http_timeout=120, files={"audio": (dest.name, f, "audio/mpeg")},
                     chat_id=bot.chat_id, title=f"Ses {num}", performer=label,
                     caption=f"<b>{num})</b> {label}\n<code>{voice} {rate} {pitch}</code>",
                     parse_mode="HTML")
        log("Gönderildi:", num, voice)
    bot.send("✅ Hepsi bu kadar.")


if __name__ == "__main__":
    main()
