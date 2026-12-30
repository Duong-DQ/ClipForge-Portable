# -*- coding: utf-8 -*-
"""
Tạo project mẫu để TEST draft_builder.py mà không cần TTS/vẽ tranh thật.

Sinh ra (mặc định tại .scratch/sample_project bên cạnh script này,
hoặc thư mục do --out chỉ định):
    scenes.json      3 cảnh truyện lịch sử ngắn (tiếng Việt)
    audio/01..03.wav âm thanh test (tone sine, thời lượng khác nhau: 3.2/4.5/2.8s)
    images/01..03.png nền màu 1080x1920 (khác màu nhau, dễ nhận ra trên timeline)

Cần ffmpeg trong PATH.
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

# Windows console (cp1252/cp850) inencode được tiếng Việt -> bat buoc ra UTF-8
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SCENES = [
    {
        "id": 1,
        "text": "Cơn bão lớn nổi lên giữa đêm, sóng cao ngất trời, đẩy chiếc thuyền nhỏ lênh đênh ra khơi.",
        "prompt": "Test scene 1 - navy blue background",
    },
    {
        "id": 2,
        "text": "Cha con ngư dân bám chặt thân thuyền, vượt qua từng đợt sóng dữ, giữ vững niềm tin sẽ về tới bờ.",
        "prompt": "Test scene 2 - dark red background",
    },
    {
        "id": 3,
        "text": "Bình minh lên, bão tan. Chiếc thuyền cập bến bình an, cả làng reo vui đón hai cha con trở về.",
        "prompt": "Test scene 3 - deep green background",
    },
]

AUDIO_SPECS = [
    ("01.wav", 3.2, 330),
    ("02.wav", 4.5, 440),
    ("03.wav", 2.8, 550),
]

IMAGE_SPECS = [
    ("01.png", "0x1a2a4a"),
    ("02.png", "0x4a1a1a"),
    ("03.png", "0x1a4a2a"),
]


def run(cmd: list) -> None:
    print("  $", " ".join(cmd))
    subprocess.run(cmd, check=True, capture_output=True)


def main():
    ap = argparse.ArgumentParser(description="Tạo project mẫu 3 cảnh để test draft_builder")
    ap.add_argument("--out", default=None,
                    help="Thư mục đích (mặc định: <repo>/.scratch/sample_project)")
    args = ap.parse_args()

    if shutil.which("ffmpeg") is None:
        raise SystemExit("Không tìm thấy ffmpeg trong PATH - cần ffmpeg để tạo file mẫu")

    out = Path(args.out).resolve() if args.out else Path(__file__).resolve().parent / ".scratch" / "sample_project"
    if out.exists():
        # chi don cac file/thu muc do tool sinh ra, khong xoa ca thu muc cua nguoi dung
        for name in ("audio", "images"):
            d = out / name
            if d.is_dir():
                shutil.rmtree(d)
        for name in ("scenes.json", "subtitles.srt", "subtitles_en.srt", "preview.mp4", "lang.json",
                     "kich_ban.rst", "parts.json", "story_hash.txt"):
            f = out / name
            if f.is_file():
                f.unlink()
        for d in sorted(out.glob("part_[0-9][0-9]")) + [out / "_old_parts"]:
            if d.is_dir():
                shutil.rmtree(d)
    (out / "audio").mkdir(parents=True)
    (out / "images").mkdir()

    print(f"[1/3] scenes.json -> {out / 'scenes.json'}")
    (out / "scenes.json").write_text(json.dumps(SCENES, ensure_ascii=False, indent=2), encoding="utf-8")

    print("[2/3] audio test (sine) ...")
    for name, dur, freq in AUDIO_SPECS:
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={dur}",
             "-ar", "22050", "-ac", "1", "-c:a", "pcm_s16le", str(out / "audio" / name)])

    print("[3/3] images test (1080x1920) ...")
    for name, color in IMAGE_SPECS:
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={color}:s=1080x1920:d=0.04",
             "-frames:v", "1", str(out / "images" / name)])

    print(f"\nXong! Project mẫu: {out}\n")
    print("Chạy test draft (không cần CapCut):")
    print(f"  python {Path(__file__).resolve().parent / 'draft_builder.py'} --project-dir {out} --output-dir {out.parent / 'test_draft'}")


if __name__ == "__main__":
    main()
