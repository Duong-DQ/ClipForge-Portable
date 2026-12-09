# -*- coding: utf-8 -*-
"""
CapCut Draft Builder - Phase 1 của pipeline "Truyện kể có tranh"

Nhận vào một project gồm:
    <project_dir>/scenes.json   [{"text": "...", "prompt": "..."}, ...]
    <project_dir>/audio/01.wav  lời đọc từng cảnh (GPT-SoVITS output)
    <project_dir>/images/01.png tranh minh họa từng cảnh (SDXL/ComfyUI output)

Xuất ra:
    1. Draft CapCut (draft_content.json + draft_meta_info.json) vào thư mục
       dự án của CapCut PC: mỗi cảnh = 1 ảnh kéo dài ĐÚNG thời lượng wav của
       cảnh đó + keyframe zoom (Ken Burns) + 1 đoạn audio trên track riêng.
    2. <project_dir>/subtitles.srt - phụ đề tự sinh từ scenes.json (timing
       khớp đúng audio), dùng thay cho "Auto Captions" trong CapCut.

Cách dùng (ví dụ):
    python draft_builder.py --project-dir D:\\truyen --draft-name "Truyen 01"
    python draft_builder.py --project-dir D:\\truyen --output-dir D:\\test_draft   # test không cần CapCut

Yêu cầu:
    pip install -r requirements.txt
    Media phải là WAV (audio) và PNG/JPG (ảnh).
"""

import argparse
import json
import os
import re
import sys
import uuid
from pathlib import Path

# Windows console (cp1252/cp850) không in được tiếng Việt -> buộc ra UTF-8
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import pyJianYingDraft as d

AUDIO_EXTS = (".wav", ".mp3", ".flac", ".m4a")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

# Các pattern đặt tên file media, thử theo thứ tự: 01.wav, 1.wav, scene_01.wav, scene_1.wav
NAME_PATTERNS = ("{i:02d}", "{i}", "scene_{i:02d}", "scene_{i}", "clip_{i:02d}", "clip_{i}")


# --------------------------------------------------------------------------- #
#  Tiện ích
# --------------------------------------------------------------------------- #

def find_media(project_dir: Path, subdir: str, index: int, exts: tuple) -> Path:
    """Tìm file media của cảnh thứ `index` (1-based) trong thư mục `subdir`."""
    folder = project_dir / subdir
    if not folder.is_dir():
        raise FileNotFoundError(f"Thiếu thư mục {folder}")
    for pat in NAME_PATTERNS:
        for ext in exts:
            candidate = folder / (pat.format(i=index) + ext)
            if candidate.is_file():
                return candidate
    raise FileNotFoundError(
        f"Không tìm thấy file cảnh {index} trong {folder} "
        f"(đã thử: {', '.join(p + e for p in NAME_PATTERNS[:2] for e in exts)}). "
        f"Kiểm tra: (a) số file audio/ảnh có đủ bằng số cảnh trong scenes.json? "
        f"(b) đã chạy bước tạo giọng đọc / vẽ ảnh chưa? "
        f"Trên giao diện web bấm 'Tạo media tạm' để thử nhanh."
    )


def load_scenes(scenes_path: Path) -> list:
    if not scenes_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy {scenes_path}")
    with open(scenes_path, "r", encoding="utf-8") as f:
        scenes = json.load(f)
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("scenes.json phải là một danh sách khác rỗng")
    for i, sc in enumerate(scenes, 1):
        if not isinstance(sc, dict) or not str(sc.get("text", "")).strip():
            raise ValueError(f"Scene {i} thiếu trường 'text' (lời thoại)")
    return scenes


def srt_timestamp(us: int) -> str:
    ms = round(us / 1000)
    h, ms = divmod(ms, 3600 * 1000)
    m, ms = divmod(ms, 60 * 1000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def split_text(text: str, max_len: int = 24) -> list:
    """Chia lời thoại của 1 cảnh thành các câu phụ đề ngắn (≤ max_len ký tự)."""
    text = re.sub(r"\s+", " ", text.strip())
    if not text:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?。！？,，;:])\s*", text) if p.strip()]
    chunks, cur = [], ""
    for p in parts:
        if len(cur) + len(p) + (1 if cur else 0) <= max_len:
            cur = (cur + " " + p).strip() if cur else p
            continue
        if cur:
            chunks.append(cur)
            cur = ""
        while len(p) > max_len:
            cut = p.rfind(" ", 0, max_len)
            if cut <= 0:
                cut = max_len
            chunks.append(p[:cut].strip())
            p = p[cut:].strip()
        cur = p
    if cur:
        chunks.append(cur)
    return chunks


def build_srt(cues: list, path: Path) -> None:
    lines = []
    for idx, (start_us, end_us, text) in enumerate(cues, 1):
        lines.append(str(idx))
        lines.append(f"{srt_timestamp(start_us)} --> {srt_timestamp(end_us)}")
        lines.append(text)
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8-sig")  # BOM: CapCut đọc tiếng Việt chuẩn


def find_capcut_projects_dir() -> Path:
    """Tìm thư mục chứa các draft của CapCut/Jianying PC trên Windows."""
    appdata = Path(os.environ.get("APPDATA", ""))
    candidates = [
        appdata / "CapCut" / "User Data" / "Projects" / "Comfy",
        appdata / "JianyingPro" / "User Data" / "Projects" / "Comfy",
    ]
    for c in candidates:
        if c.is_dir():
            return c
    raise FileNotFoundError(
        "Không tìm thấy thư mục dự án CapCut/Jianying trên máy này.\n"
        "  - Nếu đã cài CapCut PC: mở CapCut, tạo 1 dự án dummy rồi đóng lại, chạy lại.\n"
        "  - Hoặc chỉ định thủ công: --capcut-dir <đường dẫn .../User Data/Projects/Comfy>\n"
        "  - Hoặc test không cần CapCut: --output-dir <thư mục bất kỳ>"
    )


def patch_draft_meta(draft_folder: Path, draft_name: str, duration_us: int) -> None:
    """Sửa draft_meta_info.json: tên hiển thị + id + thời lượng."""
    meta_path = draft_folder / "draft_meta_info.json"
    if not meta_path.is_file():
        return
    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)
    meta["draft_name"] = draft_name
    meta["draft_id"] = str(uuid.uuid4()).upper()
    meta["tm_duration"] = duration_us
    meta["draft_fold_path"] = str(draft_folder.parent)
    meta["draft_root_path"] = str(draft_folder)
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- #
#  Build draft
# --------------------------------------------------------------------------- #

def build_draft(args) -> None:
    project_dir = Path(args.project_dir).resolve()
    scenes = load_scenes(project_dir / "scenes.json")
    n = len(scenes)
    print(f"[1/4] scenes.json: {n} cảnh")

    # 2. Đọc media + đo thời lượng chính xác (pymediainfo, độ phân giải micro-giây)
    print("[2/4] Đọc media + đo thời lượng audio ...")
    scene_media = []
    total_us = 0
    for i in range(1, n + 1):
        wav = find_media(project_dir, "audio", i, AUDIO_EXTS)
        img = find_media(project_dir, "images", i, IMAGE_EXTS)
        audio_mat = d.AudioMaterial(str(wav))
        video_mat = d.VideoMaterial(str(img))
        dur_us = int(audio_mat.duration)
        if dur_us <= 0:
            raise ValueError(f"Audio {wav.name} có thời lượng không hợp lệ")
        scene_media.append({
            "index": i,
            "text": str(scenes[i - 1]["text"]).strip(),
            "wav": wav,
            "img": img,
            "audio_mat": audio_mat,
            "video_mat": video_mat,
            "dur_us": dur_us,
            "start_us": total_us,
        })
        total_us += dur_us
        print(f"      cảnh {i:02d}: {wav.name} = {dur_us / 1e6:7.3f}s | {img.name} "
              f"({video_mat.width}x{video_mat.height})")

    # 3. Tạo draft
    if args.output_dir:
        projects_dir = Path(args.output_dir).resolve()
        projects_dir.mkdir(parents=True, exist_ok=True)
        mode = f"thư mục test: {projects_dir}"
    else:
        projects_dir = find_capcut_projects_dir()
        mode = f"thư mục CapCut: {projects_dir}"

    draft_name = args.draft_name or project_dir.name
    print(f"[3/4] Tạo draft '{draft_name}' vào {mode}")
    folder = d.DraftFolder(str(projects_dir))
    script = folder.create_draft(draft_name, args.width, args.height, args.fps,
                                 allow_replace=args.replace)
    script.content["id"] = str(uuid.uuid4()).upper()

    # Video track (lớp nền/main) + Audio track
    script.append_tracks([
        d.TrackSpec(d.TrackType.video, "main"),
        d.TrackSpec(d.TrackType.audio, "narration"),
    ])

    cues = []
    t_cursor = 0
    for sm in scene_media:
        start_us, dur_us = sm["start_us"], sm["dur_us"]

        img_seg = d.VideoSegment(sm["video_mat"], d.trange(start_us, dur_us))
        img_seg.add_keyframe(d.KeyframeProperty.uniform_scale, 0, args.zoom_start)
        img_seg.add_keyframe(d.KeyframeProperty.uniform_scale, dur_us, args.zoom_end)
        script.add_segment(img_seg, "main")

        audio_seg = d.AudioSegment(sm["audio_mat"], d.trange(start_us, dur_us))
        script.add_segment(audio_seg, "narration")

        # Phụ đề: chia cảnh thành các câu ngắn, phân thời gian theo độ dài câu
        chunks = split_text(sm["text"])
        total_chars = sum(len(c) for c in chunks) or 1
        cue_t = start_us
        for c in chunks:
            cue_dur = round(dur_us * len(c) / total_chars)
            cues.append((cue_t, cue_t + cue_dur, c))
            cue_t += cue_dur
        t_cursor += dur_us

    script.save()

    draft_folder = projects_dir / draft_name
    patch_draft_meta(draft_folder, draft_name, total_us)

    # 4. SRT
    srt_path = project_dir / "subtitles.srt"
    build_srt(cues, srt_path)

    print(f"[4/4] Xong!\n")
    print("  " + "=" * 62)
    print(f"  Total thời lượng : {total_us / 1e6:.2f}s ({t_cursor / 1e6:.2f}s track)")
    print(f"  Canvas           : {args.width}x{args.height} @ {args.fps}fps (9:16)")
    print(f"  Zoom mỗi cảnh    : {args.zoom_start * 100:.0f}% -> {args.zoom_end * 100:.0f}%")
    print(f"  Draft            : {draft_folder}")
    print(f"  Phụ đề SRT       : {srt_path} ({len(cues)} câu)")
    print("  " + "=" * 62)
    print("\n  Các bước tiếp theo trong CapCut PC:")
    print("    1. Mở CapCut -> thấy draft mới trong danh sách, bấm vào")
    print("    2. Bấm Preview để kiểm tra: hình + giọng đọc + zoom đã khớp chưa")
    print(f"    3. Import phụ đề: Text -> Import SRT -> chọn {srt_path.name}")
    print("    4. Thêm nhạc nền (BGM) + hiệu ứng âm thanh (SFX)")
    print("    5. Export (khuyến nghị 1080x1920, 30fps)")


def main():
    ap = argparse.ArgumentParser(
        description="Tạo draft CapCut (ảnh + giọng đọc + zoom + SRT) từ scenes.json + audio + images",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--project-dir", required=True,
                    help="Thư mục project chứa scenes.json, audio/, images/")
    ap.add_argument("--draft-name", default=None,
                    help="Tên draft hiển thị trong CapCut (mặc định: tên thư mục project)")
    ap.add_argument("--capcut-dir", default=None,
                    help="Thư mục Comfy của CapCut (mặc định: tự tìm)")
    ap.add_argument("--output-dir", default=None,
                    help="Viết draft vào thư mục test thay vì thư mục CapCut")
    ap.add_argument("--width", type=int, default=1080)
    ap.add_argument("--height", type=int, default=1920)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--zoom-start", type=float, default=1.0,
                    help="Tỷ lệ zoom đầu cảnh (1.0 = 100%%)")
    ap.add_argument("--zoom-end", type=float, default=1.10,
                    help="Tỷ lệ zoom cuối cảnh (mặc định 1.10 = 10%% zoom-in)")
    ap.add_argument("--replace", action="store_true",
                    help="Cho phép ghi đè draft đã có tên trùng")
    args = ap.parse_args()

    if args.output_dir is None and args.capcut_dir:
        args.output_dir = args.capcut_dir
    try:
        build_draft(args)
    except Exception as e:
        print(f"\n[LOI] {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
