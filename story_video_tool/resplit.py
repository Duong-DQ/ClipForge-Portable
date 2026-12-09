"""Chia lai cac phan cua 1 du an DA CO AUDIO cho dung thoi luong muc tieu.

Dung khi: da tao giong doc xong nhung cac phan dai/ngan hon 'Thoi luong moi phan'
-> do lai wav that roi chia lai canh (audio + anh duoc tai su dung, KHONG tao lai giong),
sau do dong goi lai draft CapCut cho tung phan.

Vi du:
    python resplit.py --project-dir "D:\\du-an\\truyen-cua-toi" --seconds 180 --count 2
    python resplit.py --project-dir .scratch\\x --seconds 60 --output-dir .scratch\\out
"""
import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def load_webui():
    spec = importlib.util.spec_from_file_location("webui", HERE / "webui.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser(description="Chia lai part theo thoi luong do tu audio")
    ap.add_argument("--project-dir", required=True, help="Thu muc du an (thu muc cua truyen)")
    ap.add_argument("--seconds", type=float, default=60, help="Thoi luong moi phan (giay)")
    ap.add_argument("--count", type=int, default=0, help="So phan mong muon (0 = tu chia theo thoi luong)")
    ap.add_argument("--cps", type=float, default=14, help="Toc do doc (ky tu/giay) khi thieu audio")
    ap.add_argument("--draft-name", default="", help="Tien to ten draft (mac dinh = ten thu muc)")
    ap.add_argument("--output-dir", default="", help="Thu muc test (bo trong = ghi vao CapCut that)")
    ap.add_argument("--width", type=int, default=1080)
    ap.add_argument("--height", type=int, default=1920)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--zoom-start", type=float, default=1.0)
    ap.add_argument("--zoom-end", type=float, default=1.10)
    ap.add_argument("--no-replace", action="store_true", help="Khong ghi de draft cung ten")
    ap.add_argument("--no-draft", action="store_true", help="Chi chia lai, khong dong goi draft")
    a = ap.parse_args()

    pdir = Path(a.project_dir).expanduser()
    if not pdir.is_dir():
        print(f"[LOI] Khong thay thu muc du an: {pdir}")
        return 2

    W = load_webui()
    dirs = W.list_part_dirs(pdir)
    if not dirs:
        print("[LOI] Thu muc nay khong co part_XX/scenes.json nao. Hay chay 'Bat dau' truoc de tao kich ban.")
        return 2
    wavs = sum(len(list((d / "audio").glob("*.wav"))) for d in dirs)
    if wavs == 0:
        print("[LOI] Chua co file wav nao -> khong do duoc thoi luong. Hay tao giong doc (hoac 'Tao media tam') truoc.")
        return 2

    cfg = {"parts": {"enabled": True, "seconds": a.seconds, "count": a.count, "cps": a.cps}}
    print(f"Chia lai: {len(dirs)} phan hien co, {wavs} file wav, muc tieu {a.seconds:.0f}s/phan ...")
    W.rebalance_parts(cfg, pdir)

    meta = json.loads((pdir / "parts.json").read_text(encoding="utf-8")).get("parts", [])
    total = 0.0
    print(f"\nKet qua: {len(meta)} phan")
    for p in meta:
        total += float(p.get("actual_s") or 0)
        print(f"  {p['dir']}: {p['scenes']} canh, {p['actual_s']}s (muc tieu {a.seconds:.0f}s)")
    print(f"  Tong: {total:.1f}s")
    if not a.no_draft:
        print("\nDong goi draft CapCut ...")
        base = a.draft_name.strip() or W.pretty_name(pdir)
        for p in meta:
            d = pdir / p["dir"]
            cmd = [sys.executable, str(HERE / "draft_builder.py"), "--project-dir", str(d),
                   "--draft-name", f"{base} - P{p['index']:02d}",
                   "--width", str(a.width), "--height", str(a.height), "--fps", str(a.fps),
                   "--zoom-start", str(a.zoom_start), "--zoom-end", str(a.zoom_end)]
            if not a.no_replace:
                cmd.append("--replace")
            if a.output_dir:
                cmd += ["--output-dir", a.output_dir]
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            ok = r.returncode == 0
            tail = [l.strip() for l in (r.stdout or "").splitlines() if "Total thời lượng" in l]
            print(f"  {p['dir']}: {'OK' if ok else 'LOI'} {tail[0] if tail else ''}")
            if not ok:
                print((r.stdout or "")[-600:])
    print("\nXong.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
