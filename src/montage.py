"""FFmpeg ile 1080x1920 dikey Shorts montajı.

Her sahne: görsel/klip (Ken Burns efektli) + seslendirme + altyazı.
Sonra sahneler birleştirilir ve arka plan müziği eklenir.
"""
import textwrap
from pathlib import Path

from PIL import Image, ImageFilter, ImageFont, ImageDraw

from .common import ROOT, log, media_duration, run

FONT = ROOT / "assets" / "fonts" / "Montserrat.ttf"


def _font(size: int):
    f = ImageFont.truetype(str(FONT), size)
    try:
        f.set_variation_by_name("ExtraBold")
    except Exception:  # noqa: BLE001
        pass
    return f


def _prepare_image(src: Path, dest: Path, w: int, h: int) -> Path:
    """Görseli dikey kadraja oturtur. Çok yatay görsellerde bulanık arka plan kullanır."""
    img = Image.open(src).convert("RGB")
    W, H = int(w * 1.5), int(h * 1.5)  # zoom efekti için büyük çalış
    ratio = img.width / img.height
    target = w / h
    if ratio <= target * 1.8:  # dikey ve kare görseller ekranı doldurur
        scale = max(W / img.width, H / img.height)
        img = img.resize((int(img.width * scale) + 1, int(img.height * scale) + 1), Image.LANCZOS)
        left, top = (img.width - W) // 2, (img.height - H) // 2
        out = img.crop((left, top, left + W, top + H))
    else:
        scale = max(W / img.width, H / img.height)
        bg = img.resize((int(img.width * scale) + 1, int(img.height * scale) + 1))
        left, top = (bg.width - W) // 2, (bg.height - H) // 2
        bg = bg.crop((left, top, left + W, top + H)).filter(ImageFilter.GaussianBlur(40))
        fg_scale = W / img.width
        fg = img.resize((W, int(img.height * fg_scale)), Image.LANCZOS)
        bg.paste(fg, (0, (H - fg.height) // 2))
        out = bg
    out.save(dest, quality=93)
    return dest


def _caption_png(text: str, dest: Path, w: int, h: int) -> Path:
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    font = _font(78)
    lines = textwrap.wrap(text.upper() if len(text) < 18 else text, width=18)
    line_h = 98
    y = int(h * 0.62) - (len(lines) * line_h) // 2
    for line in lines:
        tw = d.textlength(line, font=font)
        d.text(((w - tw) / 2, y), line, font=font, fill=(255, 255, 255),
               stroke_width=7, stroke_fill=(0, 0, 0))
        y += line_h
    img.save(dest)
    return dest


def _chunks(text: str, max_words: int = 6) -> list:
    words = text.split()
    n = max(1, -(-len(words) // max_words))
    size = -(-len(words) // n)
    return [" ".join(words[i:i + size]) for i in range(0, len(words), size)]


def _scene(i, kind, visual, voice, text, dur, w, h, fps, subtitles, outdir: Path) -> Path:
    out = outdir / f"clip_{i:02d}.mp4"
    frames = int(dur * fps) + 1
    inputs, filters = [], []
    if kind == "video":
        inputs += ["-stream_loop", "-1", "-i", visual]
        filters.append(f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
                       f"crop={w}:{h},fps={fps},setsar=1,trim=duration={dur:.3f},"
                       f"setpts=PTS-STARTPTS[bg]")
    else:
        img = _prepare_image(visual, outdir / f"prep_{i:02d}.jpg", w, h)
        inputs += ["-loop", "1", "-i", img]
        zoom_in = i % 2 == 0
        z = "min(1+0.0009*on,1.25)" if zoom_in else "max(1.25-0.0009*on,1)"
        filters.append(f"[0:v]zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':"
                       f"y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps},setsar=1,"
                       f"trim=duration={dur:.3f}[bg]")
    inputs += ["-i", voice]
    last = "bg"
    if subtitles:
        parts = _chunks(text)
        total_chars = sum(len(p) for p in parts)
        voice_dur = media_duration(voice)
        t = 0.0
        for j, part in enumerate(parts):
            png = _caption_png(part, outdir / f"cap_{i:02d}_{j}.png", w, h)
            inputs += ["-i", png]
            seg = voice_dur * len(part) / total_chars
            end = dur if j == len(parts) - 1 else t + seg
            idx = 2 + j
            filters.append(f"[{last}][{idx}:v]overlay=0:0:enable='between(t,{t:.3f},{end:.3f})'[v{j}]")
            last = f"v{j}"
            t += seg
    filters.append(f"[1:a]apad,atrim=duration={dur:.3f},aresample=44100[a]")
    run(["ffmpeg", "-y", *inputs, "-filter_complex", ";".join(filters),
         "-map", f"[{last}]", "-map", "[a]", "-t", f"{dur:.3f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
         "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-ac", "2", out])
    return out


def build(cfg: dict, scenes: list, visuals: list, voices: list, music, outdir: Path) -> Path:
    v = cfg["video"]
    w, h, fps = v["width"], v["height"], v["fps"]
    outdir.mkdir(parents=True, exist_ok=True)
    clips = []
    for i, (sc, (kind, path), voice) in enumerate(zip(scenes, visuals, voices)):
        dur = media_duration(voice) + (0.9 if i == len(scenes) - 1 else 0.25)
        log(f"Montaj: sahne {i+1}/{len(scenes)} ({dur:.1f} sn)")
        clips.append(_scene(i, kind, path, voice, sc["text"], dur, w, h, fps,
                            v.get("subtitles", True), outdir))

    listfile = outdir / "clips.txt"
    listfile.write_text("".join(f"file '{c.resolve()}'\n" for c in clips))
    joined = outdir / "joined.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", listfile, "-c", "copy", joined])

    final = outdir / "final.mp4"
    total = media_duration(joined)
    if music:
        vol = v.get("music_volume", 0.12)
        fade_start = max(total - 1.5, 0)
        run(["ffmpeg", "-y", "-i", joined, "-stream_loop", "-1", "-i", music,
             "-filter_complex",
             f"[1:a]volume={vol},afade=t=in:d=0.8,afade=t=out:st={fade_start:.2f}:d=1.5,"
             f"atrim=duration={total:.3f}[m];"
             f"[0:a][m]amix=inputs=2:duration=first:normalize=0,"
             f"loudnorm=I=-14:TP=-1.5:LRA=11[a]",
             "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
             "-ar", "44100", "-movflags", "+faststart", "-t", f"{total:.3f}", final])
    else:
        log("UYARI: music/ klasöründe parça yok, video müziksiz üretiliyor.")
        run(["ffmpeg", "-y", "-i", joined, "-c", "copy", "-movflags", "+faststart", final])
    log(f"Video hazır: {final} ({total:.1f} sn)")
    return final
