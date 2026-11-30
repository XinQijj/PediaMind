"""Turn the frames recorded by record_demo.mjs into an MP4 (H.264 at the recorded desktop size, 30 fps, silent AAC).

    python scripts/demo/make_video.py [buildDir] [out.mp4]

- Everything before the "begin" marker and after "end" is cut.
- Waiting segments marked by the recorder (fast_start / fast_end, e.g. the 30-40 s vision-model call)
  are sped up by their factor.
- The video size is the size of the desktop frames (the most common landscape size), e.g. 1920x1080 or 1280x720.
- Phone-size (portrait) frames are centred on a canvas of that size with a caption at the side.
Needs ffmpeg on PATH and Pillow.
"""
import collections
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
SIZE = (1920, 1080)                              # replaced by the recorded desktop size in main()
BG = (15, 23, 42)
FONT = "C:/Windows/Fonts/msyh.ttc"


def segments(markers, start_name, end_name, key):
    out, cur = [], None
    for m in markers:
        if m["name"] == start_name:
            cur = m
        elif m["name"] == end_name and cur:
            out.append((cur["t"], m["t"], cur.get(key)))
            cur = None
    return out


def phone_frame(src: Path, dst: Path, text: str) -> None:
    k = SIZE[1] / 1080                           # layout designed for 1080 lines, scaled to the video size
    im = Image.open(src).convert("RGB")
    h = round(1000 * k)
    w = round(im.width * h / im.height)
    im = im.resize((w, h), Image.LANCZOS)
    canvas = Image.new("RGB", SIZE, BG)
    x, y = (SIZE[0] - w) // 2, round(40 * k)
    canvas.paste(im, (x, y))
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle((x - 5, y - 5, x + w + 5, y + h + 5), radius=round(28 * k), outline=(148, 163, 184), width=max(2, round(4 * k)))
    try:
        big, small = ImageFont.truetype(FONT, round(46 * k)), ImageFont.truetype(FONT, round(28 * k))
    except OSError:
        big = small = ImageFont.load_default()
    d.text((round(120 * k), round(430 * k)), text, fill=(255, 255, 255), font=big)
    d.text((round(120 * k), round(500 * k)), "同一个网址 · 菜单可左右滑动", fill=(203, 213, 225), font=small)
    canvas.save(dst, quality=94)


def main():
    build = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.gettempdir()) / "pm-demo-build"
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "demo" / "PediaMind-demo.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    frames = json.loads((build / "frames.json").read_text(encoding="utf-8"))
    markers = json.loads((build / "markers.json").read_text(encoding="utf-8"))
    global SIZE
    sizes = collections.Counter()
    for f in frames:
        with Image.open(build / "frames" / f["f"]) as im:
            f["size"] = im.size
        if im.size[0] >= im.size[1]:
            sizes[im.size] += 1
    SIZE = sizes.most_common(1)[0][0]            # the desktop size the recorder actually got
    begin = next(m["t"] for m in markers if m["name"] == "begin")
    end = next(m["t"] for m in markers if m["name"] == "end")
    fast = [(a, b, f or 4) for a, b, f in segments(markers, "fast_start", "fast_end", "factor")]
    phone = segments(markers, "phone_start", "phone_end", "side")

    def vt(x):                                   # video time of a wall-clock moment
        total = x - begin
        for a, b, f in fast:
            total -= max(0.0, min(b, x) - max(a, begin)) * (1 - 1 / f)
        return total

    # the picture on screen at "begin" is the last frame received before it
    before = [f for f in frames if f["t"] <= begin]
    used = ([dict(before[-1], t=begin)] if before else []) + [f for f in frames if begin < f["t"] < end]
    norm = build / "norm"
    norm.mkdir(exist_ok=True)
    lines = ["ffconcat version 1.0"]
    n_phone = 0
    for i, f in enumerate(used):
        t1 = used[i + 1]["t"] if i + 1 < len(used) else end
        dur = vt(t1) - vt(f["t"])
        if dur <= 0:
            continue
        src = build / "frames" / f["f"]
        size = tuple(f["size"])
        if size != SIZE:
            side = next((s for a, b, s in phone if a - 1 <= f["t"] <= b + 1), "") or ""
            dst = norm / f["f"]
            if side or size[0] < size[1]:
                phone_frame(src, dst, side or "手机上同样可以使用")
                n_phone += 1
            else:                                # another landscape size: fit (up or down) and letterbox
                with Image.open(src) as im:
                    im = im.convert("RGB")
                    r = min(SIZE[0] / im.width, SIZE[1] / im.height)
                    im = im.resize((round(im.width * r), round(im.height * r)), Image.LANCZOS)
                    c = Image.new("RGB", SIZE, BG)
                    c.paste(im, ((SIZE[0] - im.width) // 2, (SIZE[1] - im.height) // 2))
                    c.save(dst, quality=94)
            src = dst
        lines += [f"file '{src.as_posix()}'", f"duration {dur:.4f}"]
    lines.append(lines[-2])                      # concat demuxer: repeat the last file so its duration is used
    lst = build / "list.ffconcat"
    lst.write_text("\n".join(lines) + "\n", encoding="utf-8")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-f", "concat", "-safe", "0", "-i", str(lst),
           "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
           "-vf", f"fps=30,scale={SIZE[0]}:{SIZE[1]}:flags=lanczos:in_range=pc:out_range=tv,format=yuv420p",
           "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-c:a", "aac", "-b:a", "64k",
           "-shortest", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    dur = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(out)],
                         capture_output=True, text=True).stdout.strip()
    chapters = [(vt(m["t"]), m["label"]) for m in markers if m["name"] == "chapter"]
    if chapters:
        print("chapters: " + "  ".join(f"{int(x // 60)}:{int(x % 60):02d} {label}" for x, label in chapters))
    sped = sum(b - a for a, b, _ in fast)
    print(f"{out}  {SIZE[0]}x{SIZE[1]}, {float(dur):.0f} s, {out.stat().st_size / 1e6:.1f} MB; {len(used)} frames "
          f"({n_phone} phone); {sped:.0f} s of waiting sped up")


if __name__ == "__main__":
    main()
