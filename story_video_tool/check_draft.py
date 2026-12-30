# -*- coding: utf-8 -*-
"""
Kiểm tra cấu trúc một draft CapCut đã build (chạy được không cần CapCut).

Dùng trước khi mở CapCut để biết draft có "sạch" về mặt cấu trúc không.
Nếu PASS mà CapCut vẫn không mở được -> lỗi do phiên bản CapCut (xem README, mục Calibrate).

Cách dùng:
    python check_draft.py <đường-dẫn-thư-mục-draft>
    (thư mục draft = thư mục chứa draft_content.json)
"""

import json
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    draft_dir = Path(sys.argv[1]).resolve()
    content_path = draft_dir / "draft_content.json"
    if not content_path.is_file():
        print(f"KHÔNG TÌM THẤY {content_path}")
        sys.exit(2)

    c = json.load(open(content_path, encoding="utf-8"))
    errors, warnings = [], []

    print(f"Draft: {draft_dir.name}")
    print(f"  canvas: {c.get('canvas_config')}  fps: {c.get('fps')}")
    total = c.get("duration", 0)
    print(f"  duration: {total / 1e6:.3f}s")

    tracks = {t.get("type"): t for t in c.get("tracks", [])}
    for t in c.get("tracks", []):
        print(f"  track {t.get('type'):6s} '{t.get('name')}': {len(t.get('segments', []))} segments")
        for s in t.get("segments", []):
            tr = s.get("target_timerange", {})
            kfs = {k.get("property_type"): len(k.get("keyframe_list", []))
                   for k in s.get("common_keyframes", [])}
            print(f"     start={tr.get('start', 0) / 1e6:8.3f}s dur={tr.get('duration', 0) / 1e6:8.3f}s kf={kfs or '-'}")

    # Kiểm tra cấu trúc
    if "video" not in tracks:
        errors.append("thiếu track video")
    if "audio" not in tracks:
        warnings.append("không có track audio (chế độ KHÔNG tạo giọng đọc — SRT vẫn khớp video ảnh)")
    for tname in ("video", "audio"):
        for s in tracks.get(tname, {}).get("segments", []):
            mid = s.get("material_id")
            mat_list = c.get("materials", {}).get(tname + "s", []) if tname == "video" else c.get("materials", {}).get("audios", [])
            if not any(m.get("id") == mid for m in mat_list):
                errors.append(f"segment {str(mid)[:8]} trỏ tới material không tồn tại trong materials.{tname + 's' if tname == 'video' else 'audios'}")
            for ref in s.get("extra_material_refs", []):
                if not any(m.get("id") == ref for m in c.get("materials", {}).get("speeds", [])):
                    warnings.append(f"segment {str(mid)[:8]}: extra_material_ref {str(ref)[:8]} không có trong materials.speeds")
    # File media phải tồn tại
    for m in c.get("materials", {}).get("videos", []):
        if not Path(m.get("path", "")).is_file():
            errors.append(f"file media không tồn tại: {m.get('path')}")
    for m in c.get("materials", {}).get("audios", []):
        if not Path(m.get("path", "")).is_file():
            errors.append(f"file media không tồn tại: {m.get('path')}")
    # Meta
    meta_path = draft_dir / "draft_meta_info.json"
    if not meta_path.is_file():
        errors.append("thiếu draft_meta_info.json")
    else:
        m = json.load(open(meta_path, encoding="utf-8"))
        if not m.get("draft_name"):
            warnings.append("draft_meta_info.json: draft_name trống (CapCut có thể hiển thị tên lạ)")

    if warnings:
        print("\nWARNINGS:")
        for w in warnings:
            print("  !", w)
    if errors:
        print("\nFAIL:")
        for e in errors:
            print("  -", e)
        sys.exit(1)
    print("\nPASS - cấu trúc draft hợp lệ, file media tồn tại.")


if __name__ == "__main__":
    main()
