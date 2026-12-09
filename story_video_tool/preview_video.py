"""Render MP4 xem truoc tu du an (scenes.json + audio/ + images/) bang ffmpeg.

Dung de kiem tra nhanh ket qua tren may KHONG co CapCut: hinh anh duoc keo gian
dung bang thoi luong am thanh + hieu ung zoom nhe, giong het ban CapCut se dung.

  python preview_video.py --project-dir .scratch\\sample_project
  python preview_video.py --project-dir D:\\du-an --out D:\\du-an\\preview.mp4
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

AUDIO_EXT = (".wav", ".mp3", ".flac", ".m4a")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
VIDEO_EXT = (".mp4", ".mov")


def die(msg: str) -> None:
    print(f"[LOI] {msg}")
    sys.exit(1)


def tool(name: str) -> str:
    p = shutil.which(name)
    if not p:
        die(f"Khong tim thay '{name}' trong PATH. Cai ffmpeg roi thu lai (winget install Gyan.FFmpeg).")
    return p


def find_media(folder: Path, idx: int, exts: tuple, extra=()) -> Path:
    names = [f"{idx:02d}", f"{idx}"] + [f"{p}{idx:02d}" for p in extra] + [f"{p}{idx}" for p in extra]
    for stem in names:
        for ext in exts:
            f = folder / f"{stem}{ext}"
            if f.is_file():
                return f
    die(f"Khong tim thay file cua canh {idx} trong {folder} (da thu {', '.join(exts)}).")


def duration(ffprobe: str, path: Path) -> float:
    out = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(out.stdout.strip())
    except ValueError:
        die(f"Khong doc duoc thoi luong: {path}")


def render_scene(ffmpeg: str, img: Path, audio: Path, out: Path, dur: float,
                 w: int, h: int, fps: int, z0: float, z1: float, fit: str = "crop") -> None:
    frames = max(1, int(round(dur * fps)))
    delta = (z1 - z0) / frames
    # phong to 2x truoc khi zoom de khong bi mo
    if fit == "pad":
        # giu tron ven anh, them vien den tren/duoi (hoac trai/phai)
        prep = (
            f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=decrease,"
            f"pad={w * 2}:{h * 2}:(ow-iw)/2:(oh-ih)/2:color=black,"
        )
    else:
        # lap day khung hinh, cat bot phan thua (mac dinh)
        prep = (
            f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,"
            f"crop={w * 2}:{h * 2},"
        )
    vf = (
        prep +
        f"zoompan=z='min({z0}+{delta:.8f}*on,{z1})'"
        f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={w}x{h}:fps={fps},"
        f"format=yuv420p"
    )
    cmd = [
        ffmpeg, "-y", "-loglevel", "error",
        "-loop", "1", "-i", str(img),
        "-i", str(audio),
        "-filter_complex", f"[0:v]{vf}[v]",
        "-map", "[v]", "-map", "1:a",
        "-t", f"{dur:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
        "-movflags", "+faststart",
        str(out),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        die(f"ffmpeg loi o canh {out.name}: {r.stderr.strip()[:400]}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Render MP4 xem truoc tu du an story video")
    ap.add_argument("--project-dir", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--width", type=int, default=1080)
    ap.add_argument("--height", type=int, default=1920)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--zoom-start", type=float, default=1.0)
    ap.add_argument("--zoom-end", type=float, default=1.10)
    ap.add_argument("--fit", choices=("crop", "pad"), default="crop",
                    help="crop = lap day khung, cat mep anh; pad = giu nguyen anh, them vien den")
    ap.add_argument("--keep", action="store_true", help="giu cac file tam")
    args = ap.parse_args()

    pdir = Path(args.project_dir).expanduser().resolve()
    scenes_file = pdir / "scenes.json"
    if not scenes_file.is_file():
        die(f"Khong thay scenes.json trong {pdir}")
    scenes = json.loads(scenes_file.read_text(encoding="utf-8"))
    if not isinstance(scenes, list) or not scenes:
        die("scenes.json rong.")
    out = Path(args.out).expanduser() if args.out else pdir / "preview.mp4"
    tmp = pdir / ".preview_tmp"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)

    ffmpeg, ffprobe = tool("ffmpeg"), tool("ffprobe")
    total = 0.0
    listfile = tmp / "list.txt"
    lines = []
    for idx in range(1, len(scenes) + 1):
        img = find_media(pdir / "images", idx, IMAGE_EXT)
        aud = find_media(pdir / "audio", idx, AUDIO_EXT)
        dur = duration(ffprobe, aud)
        total += dur
        seg = tmp / f"seg_{idx:03d}.mp4"
        print(f"[{idx}/{len(scenes)}] {img.name} + {aud.name} -> {dur:.3f}s")
        render_scene(ffmpeg, img, aud, seg, dur, args.width, args.height, args.fps,
                     args.zoom_start, args.zoom_end, args.fit)
        lines.append(f"file '{seg.as_posix()}'")
    listfile.write_text("\n".join(lines), encoding="utf-8")

    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
           "-i", str(listfile), "-c", "copy", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        die(f"Ghep video loi: {r.stderr.strip()[:400]}")
    if not args.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nXONG: {out}")
    print(f"Tong thoi luong: {total:.3f}s | {args.width}x{args.height}@{args.fps}fps | zoom {args.zoom_start}->{args.zoom_end} | fit={args.fit}")


if __name__ == "__main__":
    main()
