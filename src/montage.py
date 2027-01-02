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


def _wrap(d, text, font, max_w):
    words, lines, cur = text.split(), [], ""
    for wd in words:
        t = (cur + " " + wd).strip()
        if d.textlength(t, font=font) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = wd
    if cur:
        lines.append(cur)
    return lines


def _card_png(dest: Path, w: int, h: int, header: str = "", question: str = "",
              rows=(), highlight: int = -1, number: str = "", banner: str = "") -> Path:
    """Quiz kartı: başlık, soru metni, seçenek satırları ve isteğe bağlı büyük sayaç."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad, box_w = 36, w - 120
    f_head, f_q, f_row = _font(50), _font(62), _font(56)
    q_lines = _wrap(d, question, f_q, box_w - 2 * pad) if question else []
    row_h, gap = 104, 22
    total = pad + (70 if header else 0) + len(q_lines) * 78 + (30 if rows and q_lines else 0) \
        + len(rows) * (row_h + gap) + pad
    x0, y0 = 60, int(h * 0.56) - total // 2
    d.rounded_rectangle([x0, y0, x0 + box_w, y0 + total], radius=40, fill=(10, 14, 30, 200))
    y = y0 + pad
    if header:
        tw = d.textlength(header, font=f_head)
        d.text(((w - tw) / 2, y), header, font=f_head, fill=(255, 205, 0))
        y += 70
    for line in q_lines:
        tw = d.textlength(line, font=f_q)
        d.text(((w - tw) / 2, y), line, font=f_q, fill=(255, 255, 255))
        y += 78
    if rows and q_lines:
        y += 30
    for i, row in enumerate(rows):
        hl = i == highlight
        d.rounded_rectangle([x0 + pad, y, x0 + box_w - pad, y + row_h], radius=24,
                            fill=(39, 174, 96, 255) if hl else (255, 255, 255, 240))
        font = f_row
        while d.textlength(row, font=font) > box_w - 4 * pad and font.size > 34:
            font = _font(font.size - 4)
        d.text((x0 + 2 * pad, y + (row_h - font.size) / 2 - 6), row, font=font,
               fill=(255, 255, 255) if hl else (20, 24, 40))
        y += row_h + gap
    if banner:
        f_b = _font(76)
        lines = _wrap(d, banner, f_b, w - 140)
        by = int(h * 0.13)
        for line in lines:
            tw = d.textlength(line, font=f_b)
            d.text(((w - tw) / 2, by), line, font=f_b, fill=(255, 205, 0),
                   stroke_width=8, stroke_fill=(0, 0, 0))
            by += 96
    if number:
        f_num = _font(420)
        tw = d.textlength(number, font=f_num)
        d.text(((w - tw) / 2, int(h * 0.12)), number, font=f_num, fill=(255, 205, 0),
               stroke_width=14, stroke_fill=(0, 0, 0))
    img.save(dest)
    return dest


def _overlays(sc: dict, voice_dur: float, dur: float, w: int, h: int, i: int,
              outdir: Path, subtitles: bool) -> list:
    """(png, başlangıç, bitiş) listesi döner."""
    kind = sc.get("kind")
    p = lambda name: outdir / f"ov_{i:02d}_{name}.png"  # noqa: E731
    if kind == "question":
        return [(_card_png(p("q"), w, h, "SORU", sc.get("screen", sc["text"])), 0, dur)]
    if kind == "options":
        return [(_card_png(p("o"), w, h, "", sc.get("screen", ""), sc["options"]), 0, dur)]
    if kind == "think":
        return [(_card_png(p("t"), w, h, "", sc.get("screen", ""), sc.get("options", []),
                           banner=sc.get("banner", "")), 0, dur)]
    if kind == "countdown":
        step = min(1.0, dur / 3)
        return [(_card_png(p(f"c{n}"), w, h, "", sc.get("screen", ""), sc.get("options", []),
                           number=str(n), banner=sc.get("banner", "")),
                 k * step, dur if n == 1 else (k + 1) * step)
                for k, n in enumerate((3, 2, 1))]
    if kind == "answer":
        return [(_card_png(p("a"), w, h, "DOĞRU CEVAP", "", [sc["answer"]], highlight=0), 0, dur)]
    if not subtitles or not sc.get("text"):
        return []
    parts = _chunks(sc["text"])
    total_chars = sum(len(x) for x in parts)
    res, t = [], 0.0
    for j, part in enumerate(parts):
        seg = voice_dur * len(part) / total_chars
        end = dur if j == len(parts) - 1 else t + seg
        res.append((_caption_png(part, outdir / f"cap_{i:02d}_{j}.png", w, h), t, end))
        t += seg
    return res


def _chunks(text: str, max_words: int = 6) -> list:
    words = text.split()
    n = max(1, -(-len(words) // max_words))
    size = -(-len(words) // n)
    return [" ".join(words[i:i + size]) for i in range(0, len(words), size)]


def _motion(i: int, frames: int):
    """Her sahnede farklı kamera hareketi: yakınlaş, uzaklaş, sağa/sola/yukarı kaydır."""
    p = f"(on/{frames})"
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    moves = [
        (f"1+0.22*{p}", cx, cy),                                   # yakınlaş
        (f"1.22-0.22*{p}", cx, cy),                                # uzaklaş
        ("1.2", f"(iw-iw/zoom)*{p}", cy),                          # sola kaydır
        ("1.2", f"(iw-iw/zoom)*(1-{p})", cy),                      # sağa kaydır
        (f"1.12+0.08*{p}", cx, f"(ih-ih/zoom)*(1-{p})"),           # yukarı kaydır
    ]
    return moves[i % len(moves)]


def _scene(i, sc, kind, visual, voice, dur, w, h, fps, subtitles, outdir: Path) -> Path:
    out = outdir / f"clip_{i:02d}.mp4"
    frames = int(dur * fps) + 1
    inputs, filters = [], []
    if kind == "video":
        start = float(sc.get("clip_start") or 0)
        inputs += ["-stream_loop", "-1"] + (["-ss", f"{start:.2f}"] if start else []) + ["-i", visual]
        filters.append(f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
                       f"crop={w}:{h},fps={fps},setsar=1,trim=duration={dur:.3f},"
                       f"setpts=PTS-STARTPTS[bg]")
    else:
        img = _prepare_image(visual, outdir / f"prep_{i:02d}.jpg", w, h)
        inputs += ["-loop", "1", "-i", img]
        z, x, y = _motion(i, frames)
        filters.append(f"[0:v]zoompan=z='{z}':d={frames}:x='{x}':y='{y}':"
                       f"s={w}x{h}:fps={fps},setsar=1,trim=duration={dur:.3f}[bg]")
    # sahne girişi: kısa geçiş, cevapta beyaz parlama
    if sc.get("kind") == "answer":
        filters[-1] = filters[-1].replace("[bg]", ",fade=t=in:st=0:d=0.35:color=white[bg]")
    elif i > 0 and sc.get("same_visual") is None:
        filters[-1] = filters[-1].replace("[bg]", ",fade=t=in:st=0:d=0.18[bg]")
    inputs += ["-i", voice]
    last = "bg"
    for j, (png, t0, t1) in enumerate(_overlays(sc, media_duration(voice), dur, w, h, i,
                                                outdir, subtitles)):
        inputs += ["-i", png]
        filters.append(f"[{last}][{2 + j}:v]overlay=0:0:enable='between(t,{t0:.3f},{t1:.3f})'[v{j}]")
        last = f"v{j}"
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
        pause = 0.9 if i == len(scenes) - 1 else (0.0 if sc.get("kind") in ("countdown", "think") else 0.25)
        dur = media_duration(voice) + pause
        log(f"Montaj: sahne {i+1}/{len(scenes)} ({dur:.1f} sn)")
        clips.append(_scene(i, sc, kind, path, voice, dur, w, h, fps,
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
