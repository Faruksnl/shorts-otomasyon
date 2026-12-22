"""Farklı ücretsiz sesleri aynı metinle okutup Telegram'a örnek olarak gönderir.
Çalıştırma: python -m src.voice_samples"""
import asyncio
from pathlib import Path

from .common import WORK, log
from .telegram import Bot
from .tts import _speak

TEXT = ("Dünya Kupası, herkesin dört yılda bir heyecanla beklediği turnuva. "
        "Tarihe geçen isimleri biliyor musun? Bu isimlerden biri öyle bir şey yaptı ki, "
        "rekoru tam altmış yıldır kırılamadı. Peki kim? A: Jüst Fonten. B: Miroslav Kloze. "
        "C: Pele. Üç, iki, bir! Doğru cevap A!")

VOICES = [
    ("1", "tr-TR-AhmetNeural", "+0%", "+0Hz", "Ahmet (Türkçe erkek, normal hız)"),
    ("2", "tr-TR-AhmetNeural", "+5%", "-4Hz", "Ahmet (biraz kalın, hafif hızlı)"),
    ("3", "tr-TR-EmelNeural", "+0%", "+0Hz", "Emel (Türkçe kadın)"),
    ("4", "en-US-AndrewMultilingualNeural", "+0%", "+0Hz", "Andrew (çok dilli, erkek)"),
    ("5", "en-US-BrianMultilingualNeural", "+0%", "+0Hz", "Brian (çok dilli, erkek)"),
    ("6", "de-DE-FlorianMultilingualNeural", "+0%", "+0Hz", "Florian (çok dilli, erkek)"),
    ("7", "en-US-AvaMultilingualNeural", "+0%", "+0Hz", "Ava (çok dilli, kadın)"),
    ("8", "en-US-EmmaMultilingualNeural", "+0%", "+0Hz", "Emma (çok dilli, kadın)"),
]


def main():
    bot = Bot()
    out = WORK / "voice_samples"
    out.mkdir(parents=True, exist_ok=True)
    bot.send("🎙 <b>Ses örnekleri</b> geliyor. Hepsi aynı metni okuyor. "
             "Beğendiğinin numarasını Claude'a yazman yeterli.")
    for num, voice, rate, pitch, label in VOICES:
        dest = out / f"ses_{num}.mp3"
        try:
            asyncio.run(_speak(TEXT, voice, rate, dest, pitch))
        except Exception as e:  # noqa: BLE001
            log(f"{voice} başarısız:", e)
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
