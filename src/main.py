"""Günlük Shorts akışı:
fikir -> Telegram onayı -> senaryo -> müzik + seslendirme + görseller -> montaj
-> Telegram onayı -> YouTube'a yükleme.

Çalıştırma:  python -m src.main            (normal)
             python -m src.main --no-upload (her şey yapılır ama YouTube'a yüklenmez)
"""
import argparse
from pathlib import Path
import os
import html
import random
import shutil
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone

from . import llm, montage, music, sources, tts, visuals
from .common import ROOT, WORK, load_config, log, media_duration, read_json, write_json
from .common import run as run_ffmpeg
from .telegram import Bot

HISTORY = ROOT / "data" / "history.json"


def esc(s: str) -> str:
    return html.escape(str(s), quote=False)


def choose_topic(bot: Bot, cfg: dict, history: dict):
    import datetime as _dt
    news, today = sources.news(), sources.on_this_day(_dt.date.today())
    cutoff = (_dt.date.today() - _dt.timedelta(days=14)).isoformat()
    recent_people = [p for e in history.get("offered", []) if e.get("date", "") >= cutoff
                     for p in e.get("people", [])]
    pool = []  # doğrulamadan geçen fikirler birikir
    for _ in range(4):
        tries = 0
        while len(pool) < 2 and tries < 5:
            tries += 1
            past = (history["topics"] + [e["title"] for e in history.get("offered", [])]
                    + [o["title"] for o in pool])
            try:
                for o in llm.topic_options(cfg, past, recent_people, news, today):
                    if o["title"] not in [x["title"] for x in pool]:
                        pool.append(o)
            except Exception as e:  # noqa: BLE001
                log("Fikir üretilemedi:", e)
        if not pool:
            bot.send("⚠️ Bugün doğruluk kontrolünden geçen fikir bulunamadı. "
                     "İstediğin bir konu varsa bana yaz, onu hazırlayayım.")
            return None
        opts, pool = pool[:2], pool[2:]
        for o in opts:
            history.setdefault("offered", []).append(
                {"date": _dt.date.today().isoformat(), "title": o["title"], "people": o["people"]})
            recent_people += o["people"]
        history["offered"] = history["offered"][-200:]
        write_json(HISTORY, history)
        text = "🌅 <b>Günaydın! Bugünün Shorts fikirleri:</b>\n\n"
        for label, o in zip("AB", opts):
            text += f"<b>{label})</b> {esc(o['title'])}\n<i>{esc(o['pitch'])}</i>\n\n"
        text += "Hangisini hazırlayayım?"
        msg = bot.send(text, buttons=[
            [{"text": ('🅰️ A' if i == 0 else '🅱️ B'),
              "callback_data": "AB"[i]} for i in range(len(opts))],
            [{"text": "🔄 Başka fikirler", "callback_data": "new"},
             {"text": "⏭ Bugün atla", "callback_data": "skip"}],
        ])
        choice = bot.wait_choice(msg["message_id"], set("AB"[:len(opts)]) | {"new", "skip"},
                                 cfg["approval"]["topic_wait_minutes"])
        if choice is None:
            return None  # cevap gelmedi: sessizce bitir (kullanıcı mesaj istemiyor)
        if choice == "skip":
            bot.send("👍 Tamam, bugün atlıyoruz.")
            return None
        if choice in ("A", "B"):
            return opts[0 if choice == "A" else 1]
    bot.send("Yeterince fikir denendi, bugün atlıyorum.")
    return None


def _rate_pct(rate: str) -> int:
    return int(rate.replace("%", "").replace("+", "") or 0)


def fit_duration(cfg: dict, scenes: list, outdir):
    """Seslendirmeyi max_seconds içine sığdırır: önce biraz hızlandırır,
    yetmezse ortadaki sahneleri çıkarır."""
    v = cfg["video"]
    limit = v.get("max_seconds", 30) - 0.25 * len(scenes) - 0.9
    rate = _rate_pct(v.get("voice_rate", "+0%"))
    rate_cap = rate + int(v.get("max_speedup", 8))  # sesi en fazla bu kadar hızlandır
    voice_list = [v["voice"]] + [x for x in v.get("voice_fallbacks", []) if x != v["voice"]]
    voices, used = tts.synthesize_with_fallback(scenes, voice_list, f"{rate:+d}%", outdir,
                                                v.get("voice_pitch", "+0Hz"))
    speech = [p for p, sc in zip(voices, scenes) if sc.get("kind") not in ("countdown", "think")]
    total = sum(media_duration(p) for p in voices)
    if total > limit and speech:
        # Ses servisine tekrar gitmeden, sesi tonunu bozmadan yerelde hızlandır (atempo)
        speech_total = sum(media_duration(p) for p in speech)
        fixed = total - speech_total
        factor = min((speech_total / max(limit - fixed, 1)) * 1.02,
                     1 + (rate_cap - rate) / 100)
        log(f"Seslendirme {total:.1f} sn, konuşma x{factor:.2f} hızlandırılıyor")
        for i, (p, sc) in enumerate(zip(voices, scenes)):
            if sc.get("kind") in ("countdown", "think"):
                continue
            fast = p.with_name(p.stem + "_fast.mp3")
            run_ffmpeg(["ffmpeg", "-y", "-i", p, "-filter:a", f"atempo={factor:.3f}", fast])
            voices[i] = fast
    durs = [media_duration(p) for p in voices]
    while sum(durs) + 0.25 * len(durs) + 0.9 > v.get("max_seconds", 30):
        # sadece hikâye/anlatım sahneleri çıkarılabilir; soru, seçenek, sayaç ve cevap kalır
        removable = [k for k, sc in enumerate(scenes) if sc.get("kind") in (None, "story")]
        keep_min = 1 if any(sc.get("kind") == "story" for sc in scenes) else 3
        if len(removable) <= keep_min:
            break
        i = removable[len(removable) // 2] if len(removable) > 2 else removable[-1]
        log(f"Süre sınırı için sahne çıkarıldı: {scenes[i]['text']}")
        scenes = scenes[:i] + scenes[i + 1:]
        voices, durs = voices[:i] + voices[i + 1:], durs[:i] + durs[i + 1:]
        for sc in scenes:  # aynı görseli kullanan sahnelerin sırasını düzelt
            if sc.get("same_visual") is not None and sc["same_visual"] > i:
                sc["same_visual"] -= 1
    if used != v["voice"]:
        log(f"UYARI: ana ses çalışmadı, {used} kullanıldı")
    return voices, scenes, used


def fixed_quiz():
    """QUIZ_FILE verilmişse elle hazırlanmış ve kaynaklarla doğrulanmış senaryoyu yükler."""
    f = os.environ.get("QUIZ_FILE", "").strip()
    if not f:
        return None
    import json
    return json.loads((ROOT / f).read_text(encoding="utf-8"))


def write_script(cfg: dict, topic: dict) -> dict:
    fixed = fixed_quiz()
    if fixed:
        return llm.build_quiz(cfg, fixed)
    if cfg["channel"].get("format") == "quiz":
        return llm.quiz_script(cfg, topic, music.available_moods())
    return llm.script(cfg, topic, music.available_moods())


def script_preview(meta: dict) -> str:
    """Senaryoyu Telegram'da okunacak şekilde biçimlendirir."""
    out = [f"📝 <b>Senaryo</b>\n<b>{esc(meta['title'])}</b>\n"]
    for sc in meta["scenes"]:
        kind = sc.get("kind")
        if kind == "story":
            out.append(f"📖 {esc(sc['text'])}")
        elif kind == "question":
            out.append(f"\n❓ <b>{esc(sc['text'])}</b>")
        elif kind == "options":
            out.append("🔢 " + esc(sc["text"]))
        elif kind == "think":
            out.append(f"🤔 <i>{esc(sc.get('banner', ''))}</i>  ⏱ 3-2-1")
        elif kind == "answer":
            out.append(f"\n✅ <b>{esc(sc['text'])}</b>")
        elif kind == "fact":
            out.append(f"💡 {esc(sc['text'])}")
        elif kind != "countdown":
            out.append(f"🎙 {esc(sc['text'])}")
    return "\n".join(out)[:4000]


def approve_script(bot: Bot, cfg: dict, topic: dict):
    """Senaryoyu Telegram'a gönderir; onaylanırsa döner, iptal/süre dolarsa None."""
    for attempt in range(cfg["approval"].get("max_script_rewrites", 4) + 1):
        meta = write_script(cfg, topic)
        if not cfg["approval"].get("script_approval", True):
            return meta
        msg = bot.send(script_preview(meta), buttons=[
            [{"text": "✅ Onayla, videoyu hazırla", "callback_data": "ok"}],
            [{"text": "📝 Yeniden yaz", "callback_data": "rewrite"},
             {"text": "❌ İptal", "callback_data": "cancel"}],
        ])
        choice = bot.wait_choice(msg["message_id"], {"ok", "rewrite", "cancel"},
                                 cfg["approval"].get("script_wait_minutes", 120))
        if choice == "ok":
            return meta
        if choice is None:
            return None
        if choice == "cancel":
            bot.send("🗑 İptal edildi.")
            return None
        bot.send("✍️ Senaryoyu yeniden yazıyorum…")
    bot.send("Yeterince deneme yapıldı, bugün atlıyorum.")
    return None


def ask_for_clip(bot: Bot, cfg: dict):
    """Kullanıcıdan isteğe bağlı maç klibi ister; soru/hikâye/şık sahnelerinin arka planı olur."""
    minutes = cfg["approval"].get("clip_wait_minutes", 10)
    if not minutes:
        return None
    msg = bot.send("🎥 İstersen arka plan için bir <b>maç klibi</b> gönder (video, en fazla 20 MB). "
                   "Soru, hikâye ve şıklar bu klibin üstünde gösterilir.\n"
                   f"{minutes} dakika içinde gelmezse gerçek fotoğraflarla devam ederim.",
                   buttons=[[{"text": "⏭ Klipsiz devam", "callback_data": "noclip"}]])
    WORK.mkdir(exist_ok=True)
    kind, val = bot.wait_choice_or_video(msg["message_id"], {"noclip"}, minutes,
                                         WORK / f"clip_{int(time.time())}.mp4")
    if kind == "video":
        bot.send("✅ Klip alındı, arka planda kullanacağım.")
        return val
    return None


def produce(cfg: dict, topic: dict, seed: int, meta=None):
    """Videoyu üretir. meta verilirse senaryo yeniden yazılmaz (sadece görseller yenilenir)."""
    rng = random.Random(seed)
    if meta is None:
        meta = write_script(cfg, topic)
    scenes = meta["scenes"]
    out = WORK / f"run_{seed}"
    if out.exists():
        shutil.rmtree(out)
    track, credit = music.pick(meta.get("music_mood", ""), rng)
    voices = meta.get("_voices")
    if not voices:
        voices, scenes, used = fit_duration(cfg, scenes, WORK / f"voice_{seed}")
        meta["_voice_used"] = used
        meta["scenes"] = scenes
        meta["_voices"] = voices
    hist = read_json(HISTORY, {})
    vis = visuals.fetch_all(cfg, scenes, out / "visuals", seed, hist.get("used_stock", []))
    meta["_photo_credits"] = list(visuals.CREDITS)
    clip = meta.get("_clip")
    if clip:
        # kullanıcının klibi: soru/hikâye/şık/sayaç sahnelerinde arka plan, klip içinde ilerleyerek
        t = 0.0
        for k, sc in enumerate(scenes):
            if sc.get("kind") in ("question", "story", "options", "think", "countdown"):
                sc["clip_start"] = t
                vis[k] = ("video", Path(clip))
                t += media_duration(voices[k]) + 0.25
    meta["_stock_ids"] = list(visuals.NEW_STOCK)
    video = montage.build(cfg, scenes, vis, voices, track, out)
    return meta, video, track, credit


def send_for_manual_upload(bot: Bot, video, meta: dict):
    """API denetimi bitene kadar: orijinal kalitede dosyayı ve kopyalanacak metinleri gönderir."""
    size_mb = video.stat().st_size / 1e6
    if size_mb > 48:  # Telegram bot sınırı 50 MB
        smaller = video.with_name("final_tg.mp4")
        run_ffmpeg(["ffmpeg", "-y", "-i", video, "-c:v", "libx264", "-crf", "24", "-preset",
                    "veryfast", "-c:a", "copy", "-movflags", "+faststart", smaller])
        video = smaller
    with open(video, "rb") as f:
        bot._req("sendDocument", http_timeout=300,
                 files={"document": ("shorts.mp4", f, "video/mp4")},
                 chat_id=bot.chat_id, parse_mode="HTML",
                 caption="📥 <b>Yüklemeye hazır video</b> (orijinal kalite, sıkıştırılmamış). "
                         "İndirip YouTube uygulamasından Shorts olarak yükle.")
    tags = " ".join("#" + t.replace(" ", "") for t in meta.get("tags", [])[:5])
    bot.send("📋 <b>Başlık</b> (dokunup kopyala):\n"
             f"<code>{esc(meta['title'])}</code>\n\n"
             "📋 <b>Açıklama</b>:\n"
             f"<code>{esc(meta['description'])}\n\n{esc(tags)}</code>\n\n"
             "YouTube uygulaması → ➕ → Video yükle → bu dosyayı seç → başlık ve açıklamayı "
             "yapıştır → Kitle: <b>Hayır, çocuklara özel değil</b> → Görünürlük: Herkese açık → "
             "Yükle. Gelişmiş ayarlarda <b>'Değiştirilmiş veya yapay içerik'</b> sorusuna "
             "<b>Evet</b> de.")


def publish_time(cfg: dict, slot: int):
    """Ayarlardaki yayın saatlerinden bu videonun saatini döner (İstanbul saati).
    Saat geçmişse None (hemen yayınla)."""
    from zoneinfo import ZoneInfo
    times = cfg.get("schedule", {}).get("publish_times") or []
    if slot >= len(times):
        return None
    tz = ZoneInfo(cfg.get("schedule", {}).get("timezone", "Europe/Istanbul"))
    now = datetime.now(tz)
    hh, mm = map(int, str(times[slot]).split(":"))
    when = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return when if when > now + timedelta(minutes=20) else None


def one_video(bot: Bot, cfg: dict, history: dict, args, fixed, slot: int) -> bool:
    """Bir video: fikir -> senaryo onayı -> video onayı -> yükleme. Yayınlandıysa True."""
    topic = ({"title": fixed["title"].replace(" #Shorts", ""), "pitch": "", "people": []}
             if fixed else choose_topic(bot, cfg, history))
    if not topic:
        return False
    bot.send(f"✍️ <b>{esc(topic['title'])}</b> için senaryo yazılıyor ve denetleniyor…")
    meta = approve_script(bot, cfg, topic)
    if not meta:
        return False
    meta["_clip"] = ask_for_clip(bot, cfg)
    bot.send("🎬 Seslendirme, görseller ve montaj birkaç dakika sürer…")

    seed = int(time.time())
    meta, video, track, credit = produce(cfg, topic, seed, meta=meta)
    regen = 0
    while True:
        dur = media_duration(video)
        caption = (f"<b>{esc(meta['title'])}</b>\n\n{esc(meta['description'])}\n\n"
                   f"🎵 {esc(track.stem) if track else 'müzik yok'} · ⏱ {dur:.0f} sn")
        if meta.get("_voice_used") and meta["_voice_used"] != cfg["video"]["voice"]:
            caption += (f"\n⚠️ Ana ses o an çalışmadı, yedek ses kullanıldı: "
                        f"{esc(meta['_voice_used'].split('-')[2])}")
        buttons = [[{"text": "✅ Yayınla", "callback_data": "publish"}]]
        if regen < cfg["approval"]["max_regenerations"]:
            buttons.append([{"text": "🖼 Görselleri yenile", "callback_data": "visuals"},
                            {"text": "📝 Yeni senaryo", "callback_data": "script"}])
        buttons.append([{"text": "❌ İptal", "callback_data": "cancel"}])
        msg = bot.send_video(video, caption, buttons, cfg["video"]["width"],
                             cfg["video"]["height"], dur)
        choice = bot.wait_choice(msg["message_id"], {"publish", "visuals", "script", "cancel"},
                                 cfg["approval"]["video_wait_minutes"])
        if choice is None:
            return False
        if choice == "cancel":
            bot.send("🗑 İptal edildi, video yayınlanmadı.")
            return False
        if choice == "publish":
            break
        regen += 1
        seed += 1
        if choice == "script":
            new_meta = approve_script(bot, cfg, topic)
            if not new_meta:
                return False
            meta = new_meta
        bot.send("🔄 Yeniden hazırlıyorum…")
        meta, video, track, credit = produce(cfg, topic, seed, meta=meta)

    description = meta["description"]
    if credit:
        description += f"\n\n🎵 Müzik: {credit}"
    if meta.get("_photo_credits"):
        description += "\n\n📷 Fotoğraflar (Wikimedia Commons):\n" + "\n".join(
            f"• {c}" for c in meta["_photo_credits"])
    meta["description"] = description

    mode = cfg["youtube"].get("mode", "manual")
    if os.environ.get("UPLOAD_MODE") in ("manual", "api"):
        mode = os.environ["UPLOAD_MODE"]
    if args.no_upload:
        bot.send("🧪 Test modu: video YouTube'a <b>yüklenmedi</b>.")
    elif mode == "api":
        from . import youtube
        bot.send("⬆️ YouTube'a yükleniyor…")
        when = publish_time(cfg, (fixed or {}).get("publish_slot", slot))
        if when:
            meta["_publish_at"] = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        vid = youtube.upload(cfg, video, meta)
        if when:
            bot.send(f"🎉 Yüklendi, <b>{when.strftime('%H:%M')}</b>'de yayına girecek: "
                     f"https://youtube.com/shorts/{vid}")
        else:
            bot.send(f"🎉 Yüklendi: https://youtube.com/shorts/{vid}")
    else:
        send_for_manual_upload(bot, video, meta)
    history["topics"].append(topic["title"])
    history["used_stock"] = (history.get("used_stock", []) + meta.get("_stock_ids", []))[-300:]
    history.setdefault("log", []).append({
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "title": meta["title"],
        "uploaded": (not args.no_upload) and mode == "api",
        "video_id": locals().get("vid"),
        "uploaded_at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "publish_at": meta.get("_publish_at"),
        "approved": not args.no_upload})
    write_json(HISTORY, history)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-upload", action="store_true", help="YouTube'a yükleme yapma (test)")
    args = ap.parse_args()

    cfg = load_config()
    history = read_json(HISTORY, {"topics": []})
    WORK.mkdir(exist_ok=True)
    bot = Bot()

    try:
        fixed = fixed_quiz()
        count = 1 if fixed else int(cfg.get("schedule", {}).get("videos_per_day", 1))
        # data/queue.json: {"YYYY-MM-DD": ["quizzes/a.json", ...]} -> o günün videoları sırayla bunlar
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo("Europe/Istanbul")).strftime("%Y-%m-%d")
        queued = [] if fixed else read_json(ROOT / "data" / "queue.json", {}).get(today, [])
        started = time.time()
        for slot in range(count):
            if slot and time.time() - started > 150 * 60:
                log("Zaman yetmez, ikinci video bugün atlandı.")
                break
            if slot:
                bot.send(f"🎬 Bugünün {slot + 1}. videosu için fikirler geliyor…")
            item = fixed
            hints = cfg.get("schedule", {}).get("slot_hints") or []
            os.environ["SLOT_HINT"] = hints[slot] if slot < len(hints) else ""
            if not fixed and slot < len(queued) and queued[slot]:
                import json as _json
                item = _json.loads((ROOT / queued[slot]).read_text(encoding="utf-8"))
                os.environ["QUIZ_FILE"] = queued[slot]  # write_script hazır senaryoyu kullansın
            elif not fixed:
                os.environ.pop("QUIZ_FILE", None)
            one_video(bot, cfg, history, args, item, slot)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        try:
            bot.send(f"⚠️ Bir hata oluştu, bugünkü video tamamlanamadı:\n<code>{esc(e)[:500]}</code>")
        finally:
            sys.exit(1)


if __name__ == "__main__":
    main()
