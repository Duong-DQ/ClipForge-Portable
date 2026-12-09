#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Story Video Tool - Web UI
Nut BAT DAU / DUNG, log truc tiep, chay day chuyen:
  1) Soan kich ban (LLM, tuy chon)   2) Giong doc (GPT-SoVITS, tuy chon)
  3) Ve tranh (ComfyUI/SDXL, tuy chon)   4) Dong goi draft CapCut (luon chay)

Chay:  python webui.py            (tu mo trinh duyet)
       python webui.py --port 9000 --no-browser
Chi dung thu vien chuan cua Python (khong can pip install gi them).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
BUILD = "2026-12-09 11:10"
CONFIG_PATH = HERE / "webui_config.json"
STEP_NAMES = ["script", "tts", "images", "draft"]
STEP_LABELS = {
    "script": "Soan kich ban (LLM)",
    "tts": "Tao giong doc (GPT-SoVITS)",
    "images": "Ve tranh (ComfyUI)",
    "draft": "Dong goi draft CapCut",
}

DEFAULT_CONFIG = {
    "project_dir": str(HERE / ".scratch" / "demo_project"),
    "draft_name": "",
    "story": "",
    "story_title": "",
    "auto_split": True,
    "script_source": "",
    "prompt_extra": "",
    "group_by_story": True,
    "output_dir": "",
    "ratio": "9:16",
    "fit": "crop",
    "width": 1080,
    "height": 1920,
    "fps": 30,
    "parts": {
        "enabled": False,
        "count": 0,
        "seconds": 60,
        "cps": 14.0,
    },
    "zoom_start": 1.0,
    "zoom_end": 1.10,
    "replace": True,
    "llm": {
        "enabled": False,
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-chat",
        "scene_count": 0,
    },
    "tts": {
        "enabled": False,
        "base_url": "http://127.0.0.1:9880",
        "ref_audio": "",
        "prompt_text": "",
        "text_lang": "auto",
        "prompt_lang": "vi",
    },
    "image": {
        "enabled": False,
        "base_url": "http://127.0.0.1:8188",
        "workflow_file": "",
        "seed": 0,
    },
}

LOCK = threading.Lock()
STOP_EVENT = threading.Event()
STATE = {
    "state": "idle",  # idle | running | stopping | done | error
    "stages": {k: {"status": "pending", "note": ""} for k in STEP_NAMES},
    "logs": [],
    "result": None,
    "started_at": None,
    "finished_at": None,
}
CURRENT_PROC = None


# ----------------------------------------------------------------------------- config
def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            for k, v in saved.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
            if not saved.get("ratio"):
                # config cu chua co preset: doan tu width/height da luu
                for name, size in RATIOS.items():
                    if (cfg.get("width"), cfg.get("height")) == size:
                        cfg["ratio"] = name
                        break
        except Exception:
            pass
    apply_ratio(cfg)
    return cfg


def save_config(cfg: dict) -> None:
    apply_ratio(cfg)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


# ----------------------------------------------------------------------------- job helpers
def log(msg: str) -> None:
    line = time.strftime("%H:%M:%S") + "  " + msg
    with LOCK:
        STATE["logs"].append(line)
        if len(STATE["logs"]) > 800:
            del STATE["logs"][:200]


def set_stage(name: str, status: str, note: str = "") -> None:
    with LOCK:
        STATE["stages"][name] = {"status": status, "note": note}


def snapshot() -> dict:
    with LOCK:
        snap = json.loads(json.dumps(STATE))
    snap["build"] = BUILD
    return snap


def run_cmd(cmd: list, cwd: Path, tag: str) -> int:
    """Chay lenh con, stream log, ho tro dung giua chung."""
    global CURRENT_PROC
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    proc = subprocess.Popen(
        cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env,
    )
    CURRENT_PROC = proc
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.rstrip()
        if line:
            log(f"[{tag}] {line}")
        if STOP_EVENT.is_set():
            proc.terminate()
            break
    proc.wait()
    CURRENT_PROC = None
    return proc.returncode


def http_json(url: str, payload=None, headers=None, timeout: int = 60):
    data = None
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
    req = Request(url, data=data, headers=hdrs)
    with urlopen(req, timeout=timeout) as r:
        body = r.read()
    return json.loads(body.decode("utf-8"))


def probe(url: str, timeout: float = 0.8) -> bool:
    """Kiem tra nhanh mot service local co dang chay khong."""
    try:
        with urlopen(Request(url), timeout=timeout) as r:
            return 200 <= r.status < 500
    except HTTPError as e:
        return e.code in (401, 403, 404, 405)  # co service tra loi
    except Exception:
        return False


RATIOS = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "4:5": (1080, 1350),
    "1:1": (1080, 1080),
    "3:4": (1080, 1440),
}


def apply_ratio(cfg: dict) -> None:
    """Khung hinh luon lay tu preset (khong tin so do client gui len)."""
    r = RATIOS.get(str(cfg.get("ratio") or "9:16")) or RATIOS["9:16"]
    cfg["width"], cfg["height"] = r[0], r[1]
    if str(cfg.get("fit")) not in ("crop", "pad"):
        cfg["fit"] = "crop"


LOCAL_HOST_RE = re.compile(
    r"^(127(\.\d{1,3}){3}|localhost|::1|0\.0\.0\.0|10(\.\d{1,3}){3}"
    r"|192\.168(\.\d{1,3}){2}|172\.(1[6-9]|2\d|3[01])(\.\d{1,3}){2})$"
)


def is_local_host(host: str) -> bool:
    """May cua minh hoac trong cung mang LAN (khong phai dich vu tra phi tren Internet)."""
    return bool(host) and bool(LOCAL_HOST_RE.match((host or "").strip().lower()))


def detect_services() -> dict:
    checks = {
        "comfyui": "http://127.0.0.1:8188/system_stats",
        "gpt_sovits": "http://127.0.0.1:9880/docs",
        "ollama": "http://127.0.0.1:11434/api/tags",
    }
    res = {k: False for k in checks}

    def work(name: str, url: str) -> None:
        res[name] = probe(url)

    threads = [threading.Thread(target=work, args=(k, u), daemon=True) for k, u in checks.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(2.0)
    return res


# ----------------------------------------------------------------------------- stages
SCRIPT_SYSTEM = (
    "Ban la bien tap vien kich ban cho video ke chuyen lich su / van hoc, dang doc 9:16 cho TikTok/Reels.\n"
    "Nhiem vu: TOM TAT va VIET LAI van ban goc thanh kich ban ke chuyen, chia thanh nhieu canh.\n"
    "NGON NGU: tu nhan biet ngon ngu cua van ban goc va viet 'text' BANG CHINH NGON NGU DO\n"
    "(van ban tieng Anh -> text tieng Anh; tieng Viet -> text tieng Viet; tieng Trung -> text tieng Trung...).\n"
    "Khong dich sang ngon ngu khac. Chi rieng 'prompt' LUON viet bang TIENG ANH cho model SDXL.\n"
    "Quy tac:\n"
    "1. Giu dung su kien, ten nhan vat, dia danh, moc thoi gian cua ban goc; KHONG bia them chi tiet.\n"
    "2. Rut gon: bo cac doan liet ke, ngoai hinh phu, doan trung y; giu lai dien bien chinh.\n"
    "3. Canh 1 phai la cau mo dau gay to mo (hook), canh cuoi la cau ket dong.\n"
    "4. Moi canh 2-4 cau, doc tu nhien mat 8-15 giay; cau ngan, tranh tu kho, tranh viet tat.\n"
    "5. Moi canh co mot 'prompt' TIENG ANH mo ta dung hinh anh cua canh do:\n"
    "   boi canh, nhan vat (giong nhau giua cac canh neu cung mot nhan vat), hanh dong, anh sang,\n"
    "   phong cach tranh minh hoa lich su, bo cuc doc 9:16, khong co chu trong anh.\n"
    "   Vi du: 'old Vietnamese village at dusk, an old fisherman in brown tunic standing by a bamboo boat, "
    "warm lantern light, muted earthy palette, painterly historical illustration, vertical composition, no text'.\n"
    "6. Tra ve DUY NHAT mot JSON array, khong markdown, khong giai thich truoc/sau.\n"
    'Dinh dang: [{"text": "loi ke", "prompt": "english image prompt"}, ...]\n'
)

PARTS_FORMAT = (
    "7. Nguoi dung muon CHIA THANH NHIEU PHAN (part) de dang thanh nhieu video rieng.\n"
    "{count_hint}"
    "   Moi part dai khoang {seconds:.0f} giay doc (uoc tinh ~{budget} ky tu cho phan 'text' cua part do,\n"
    "   tieng Viet doc ~{cps:.0f} ky tu/giay). Khong dai hon 120% va khong ngan hon 70% muc nay.\n"
    "   Moi part phai ket thuc o mot tinh tiet gay to mo (cliffhanger), va part sau noi tiep part truoc.\n"
    "   Dat 'title' ngan gon, vi du: 'Phan 1: Nguoi la tren bo bien'.\n"
    "8. Tra ve DUY NHAT mot JSON object, khong markdown, khong giai thich:\n"
    'Dinh dang: {{"parts": [{{"title": "...", "scenes": [{{"text": "...", "prompt": "english image prompt"}}]}}]}}\n'
)


def script_system(parts_cfg: dict) -> str:
    """Prompt he thong: co chia part hay khong."""
    if not parts_cfg.get("enabled"):
        return SCRIPT_SYSTEM
    n = int(parts_cfg.get("count") or 0)
    count_hint = f"   Chia thanh dung {n} part.\n" if n > 0 else "   Tu chon so part phu hop voi do dai truyen.\n"
    seconds = float(parts_cfg.get("seconds") or 60)
    cps = float(parts_cfg.get("cps") or 14)
    add = PARTS_FORMAT.format(count_hint=count_hint, seconds=seconds, budget=int(seconds * cps), cps=cps)
    base = SCRIPT_SYSTEM.split("6. Tra ve DUY NHAT")[0]
    return base + add


# ----------------------------------------------------------------------------- parts
def slugify(text: str, maxlen: int = 40) -> str:
    """Ten thu muc an toan: bo dau, chi giu chu/so, noi bang '-'."""
    import re
    import unicodedata

    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("đ", "d").replace("Đ", "D")
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()
    s = re.sub(r"-{2,}", "-", s)
    return s[:maxlen].strip("-") or "truyen"


def story_hash(story: str) -> str:
    import hashlib

    return hashlib.sha1((story or "").strip().encode("utf-8")).hexdigest()


def story_folder_name(story: str) -> str:
    """Ten thu muc rieng cho moi truyen: <doan-dau-ten-truyen>_<hash ngan>."""
    return f"{slugify(story, 40)}_{story_hash(story)[:8]}"


TITLE_STAMP = "story_hash.txt"


def resolve_project_dir(cfg: dict) -> Path:
    """Thu muc lam viec thuc te: moi truyen -> 1 thu muc rieng trong 'Thu muc du an'.

    Co 'Ten truyen' -> thu muc = ten truyen (sach, de doc). Neu ten do da bi truyen khac dung
    thi them '-<hash8>' de khong ghi de. Khong co ten -> lay doan dau van ban + hash.
    """
    root = Path(str(cfg.get("project_dir") or ".")).expanduser()
    story = (cfg.get("story") or "").strip()
    title = (cfg.get("story_title") or "").strip()
    if not cfg.get("group_by_story", True) or not (story or title):
        return root
    h = story_hash(story)
    if title:
        base = slugify(title, 40)
        d = root / base
        if not d.exists():
            return d
        stamp = d / TITLE_STAMP
        if stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == h:
            return d
        try:
            empty = not any(d.iterdir())
        except OSError:
            empty = False
        if empty and not stamp.exists():
            return d
        return root / f"{base}-{h[:8]}"
    return root / story_folder_name(story)


def parts_enabled(cfg: dict) -> bool:
    return bool((cfg.get("parts") or {}).get("enabled"))


def part_dir(pdir: Path, idx: int) -> Path:
    return pdir / f"part_{idx:02d}"


def list_part_dirs(pdir: Path) -> list:
    """Cac thu muc part_XX co scenes.json, theo thu tu."""
    out = []
    for d in sorted(pdir.glob("part_[0-9][0-9]")):
        if d.is_dir() and (d / "scenes.json").is_file():
            out.append(d)
    return out


def read_parts_meta(pdir: Path) -> dict:
    f = pdir / "parts.json"
    if f.is_file():
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("parts"), list):
                return data
        except Exception:
            pass
    return {"parts": []}


def write_parts_meta(pdir: Path, parts: list) -> None:
    pdir.mkdir(parents=True, exist_ok=True)
    meta = {"parts": parts, "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    (pdir / "parts.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def wav_seconds(path: Path) -> float:
    """Do dai file wav (giay). Khong doc duoc -> 0."""
    try:
        import wave

        with wave.open(str(path), "rb") as wf:
            rate = wf.getframerate() or 1
            return wf.getnframes() / float(rate)
    except Exception:
        return 0.0


def hhmmss(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h:02d}:{m:02d}:{int(s):02d}" if h else f"{m:02d}:{s:05.2f}"


def scene_media(pdir: Path, idx: int) -> tuple:
    """(duong_dan_audio, duong_dan_anh) cua canh idx (1-based) trong 1 thu muc."""
    adir, idir = pdir / "audio", pdir / "images"
    a = next((adir / f"{idx:02d}{ext}" for ext in (".wav", ".mp3", ".flac", ".m4a") if (adir / f"{idx:02d}{ext}").is_file()), None)
    i = next((idir / f"{idx:02d}{ext}" for ext in (".png", ".jpg", ".jpeg", ".webp") if (idir / f"{idx:02d}{ext}").is_file()), None)
    return a, i


def script_rst(pdir: Path, cfg: dict, title: str = "", offset: float = 0.0, header: bool = True) -> str:
    """Noi dung file .rst: kich ban doc kem moc thoi gian (uoc tinh hoac do that tu wav)."""
    pdir = Path(pdir)
    scenes_path = pdir / "scenes.json"
    if not scenes_path.exists():
        return ""
    scenes = json.loads(scenes_path.read_text(encoding="utf-8"))
    cps = float((cfg.get("parts") or {}).get("cps") or 14)
    name = title or cfg.get("story_title") or pdir.name
    lang = read_lang(pdir, scenes, "vi")
    rows, t = [], 0.0
    for k, sc in enumerate(scenes, 1):
        a, _img = scene_media(pdir, k)
        dur = wav_seconds(a) if a else 0.0
        measured = dur > 0.05
        if not measured:
            dur = max(1.5, len(str(sc.get("text", ""))) / cps)
        rows.append((k, t, t + dur, dur, measured, sc))
        t += dur
    out = []
    if header:
        out += [
            "=" * 70,
            f"KICH BAN DOC: {name}",
            "=" * 70,
            "",
            f":Thu muc: {pdir.name}",
            f":Ngon ngu: {LANG_NAMES.get(lang, lang)}",
            f":So canh: {len(scenes)}",
            f":Tong thoi luong: {hhmmss(t)} ({t:.2f} giay)",
            f":Nguon thoi luong: {'do tu file wav' if all(r[4] for r in rows) else 'uoc tinh theo ky tu (chua co audio)'}",
            "",
            "Ghi chu: moc thoi gian ben trai la vi tri TRONG VIDEO (phut:giay).",
            "",
        ]
    for k, a0, a1, dur, measured, sc in rows:
        out += [
            "-" * 70,
            f"CANH {k:02d}   [{hhmmss(offset + a0)} --> {hhmmss(offset + a1)}]   dai {dur:.2f}s"
            + ("" if measured else "  (uoc tinh)"),
            "-" * 70,
            "",
            "LOI DOC:",
            "",
            "    " + str(sc.get("text", "")).strip().replace("\n", "\n    "),
            "",
        ]
        prompt = str(sc.get("prompt") or "").strip()
        if prompt:
            out += ["ANH (prompt):", "", "    " + prompt.replace("\n", "\n    "), ""]
    return "\n".join(out) + "\n"


def write_script_rst(pdir: Path, cfg: dict, title: str = "") -> Path | None:
    txt = script_rst(pdir, cfg, title)
    if not txt:
        return None
    p = Path(pdir) / "kich_ban.rst"
    p.write_text(txt, encoding="utf-8")
    return p


def dir_duration(d: Path, cfg: dict) -> float:
    """Tong thoi luong 1 thu muc: do tu wav, thieu thi uoc tinh theo ky tu."""
    sp = Path(d) / "scenes.json"
    if not sp.exists():
        return 0.0
    scenes = json.loads(sp.read_text(encoding="utf-8"))
    cps = float((cfg.get("parts") or {}).get("cps") or 14)
    total = 0.0
    for k, sc in enumerate(scenes, 1):
        a, _ = scene_media(d, k)
        v = wav_seconds(a) if a else 0.0
        total += v if v > 0.05 else max(1.5, len(str(sc.get("text", ""))) / cps)
    return total


def write_script_rst_all(cfg: dict, root: Path) -> list:
    """Ghi kich_ban.rst cho moi part (hoac cho ca du an neu khong chia part)."""
    out = []
    dirs = list_part_dirs(root)
    if dirs:
        for d in dirs:
            p = write_script_rst(d, cfg, part_title(root, d))
            if p:
                out.append(p)
        # 1 file tong cho ca bo truyen, moc thoi gian noi tiep
        blocks, offset, total, ok_any = [], 0.0, 0.0, False
        for d in dirs:
            txt = script_rst(d, cfg, part_title(root, d), offset=offset, header=False)
            if not txt:
                continue
            ok_any = True
            dur = dir_duration(d, cfg)
            offset += dur
            total += dur
            blocks.append(f"\n\n{'=' * 70}\nPHAN: {part_title(root, d)}\n{'=' * 70}\n\n" + txt)
        if ok_any:
            head = [
                "=" * 70,
                f"KICH BAN DOC (CA BO): {cfg.get('story_title') or Path(root).name}",
                "=" * 70,
                "",
                f":So phan: {len(dirs)}",
                f":Tong thoi luong: {hhmmss(total)} ({total:.2f} giay)",
                "",
                "Ghi chu: moc thoi gian cua phan sau da cong don thoi luong cac phan truoc.",
            ]
            p = Path(root) / "kich_ban.rst"
            p.write_text("\n".join(head) + "".join(blocks) + "\n", encoding="utf-8")
            out.append(p)
    else:
        p = write_script_rst(root, cfg)
        if p:
            out.append(p)
    if out:
        log("[kich ban] Da ghi file doc kem thoi gian: " + ", ".join(str(x) for x in out))
    return out


def write_book(pdir: Path, parts: list, lang: str, source: str = "llm-output") -> list:
    """Ghi cac part ra thu muc part_XX: scenes.json + lang.json + parts.json."""
    meta = []
    for i, p in enumerate(parts, 1):
        d = part_dir(pdir, i)
        d.mkdir(parents=True, exist_ok=True)
        scenes = p.get("scenes") or []
        (d / "scenes.json").write_text(json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8")
        write_lang(d, lang, source)
        meta.append({
            "index": i,
            "dir": d.name,
            "title": str(p.get("title") or f"Phan {i}"),
            "scenes": len(scenes),
        })
    write_parts_meta(pdir, meta)
    return meta


def rebalance_parts(cfg: dict, pdir: Path) -> None:
    """Do lai thoi luong wav thuc te roi chia lai canh cho vua muc tieu, GIU nguyen so part cua AI."""
    parts = (cfg.get("parts") or {})
    target = float(parts.get("seconds") or 60)
    cps = float(parts.get("cps") or 14)
    dirs = list_part_dirs(pdir)
    if not dirs:
        return
    items = []  # (scene, wav_path, image_path, dur)
    for d in dirs:
        scenes = json.loads((d / "scenes.json").read_text(encoding="utf-8"))
        for i, sc in enumerate(scenes, 1):
            w = d / "audio" / f"{i:02d}.wav"
            img = None
            for ext in (".png", ".jpg", ".jpeg", ".webp"):
                cand = d / "images" / f"{i:02d}{ext}"
                if cand.is_file():
                    img = cand
                    break
            items.append((sc, w, img, wav_seconds(w)))
    if not items or sum(1 for it in items if it[3] <= 0) > len(items) // 2:
        log("[chia part] Chua co du file wav de do lai thoi luong -> giu nguyen cach chia cua AI.")
        return

    def est(sc, dur) -> float:
        return dur if dur > 0 else max(2.0, len(str(sc.get("text", ""))) / max(1.0, cps))

    n_keep = len(dirs)  # so phan hien tai (AI hoac nguoi dung chia)
    total_dur = sum(est(sc, d) for sc, _w, _img, d in items)
    # SO PHAN duoc quyet dinh boi THOI LUONG DO DUOC (khong giu cung so part cua AI)
    n_calc = max(1, round(total_dur / target)) if target > 0 else n_keep
    n_final = n_calc
    n_want = int(parts.get("count") or 0)
    if n_want > 0:
        want_s = n_want * target
        if abs(want_s - total_dur) <= 0.35 * want_s:
            n_final = n_want
        elif n_want != n_calc:
            log(f"[chia part] Do lai tong {total_dur:.0f}s: {n_want} phan x {target:.0f}s = {want_s:.0f}s khong khop "
                f"-> chia {n_calc} phan de moi phan ~{target:.0f}s.")
    elif n_calc != n_keep:
        log(f"[chia part] Do lai tong {total_dur:.0f}s -> chia lai thanh {n_calc} phan "
            f"(truoc do {n_keep} phan) de moi phan ~{target:.0f}s.")
    n_final = max(1, min(n_final, len(items)))

    # chia theo moc thoi luong cong don: moi phan ~ total/n_final
    per = total_dur / n_final
    bounds = [per * k for k in range(1, n_final)]
    groups = [[] for _ in range(n_final)]
    acc = 0.0
    for it in items:
        d = est(it[0], it[3])
        mid = acc + d / 2.0
        idx = 0
        while idx < len(bounds) and mid > bounds[idx]:
            idx += 1
        groups[idx].append(it)
        acc += d
    chunks = []
    for g in groups:
        if g:
            chunks.append((g, sum(est(it[0], it[3]) for it in g)))
        elif chunks:
            # nhom rong (canh qua dai) -> gop vao nhom truoc
            prev_g, _s = chunks[-1]
            chunks[-1] = (prev_g, _s)
    if not chunks:
        return

    # gom audio + anh vao kho tam de khong ghi de len nhau
    pool = pdir / ".rebuild_pool"
    if pool.exists():
        shutil.rmtree(pool, ignore_errors=True)
    pool.mkdir(parents=True)
    seq = 0
    for chunk, _s in chunks:
        for sc, w, img, _d in chunk:
            seq += 1
            if w.is_file():
                shutil.copy2(w, pool / f"{seq:04d}.wav")
            if img is not None and img.is_file():
                shutil.copy2(img, pool / f"{seq:04d}{img.suffix.lower()}")

    old_dirs = list_part_dirs(pdir)
    old_meta = read_parts_meta(pdir).get("parts") or []
    meta = []
    seq = 0
    for n, (chunk, s) in enumerate(chunks, 1):
        d = part_dir(pdir, n)
        (d / "audio").mkdir(parents=True, exist_ok=True)
        (d / "images").mkdir(parents=True, exist_ok=True)
        # don file cua lan chia truoc (chi file dang NN.wav / NN.png)
        for f in list((d / "audio").glob("*.wav")):
            if re.fullmatch(r"\d+\.wav", f.name, re.IGNORECASE):
                f.unlink(missing_ok=True)
        for f in list((d / "images").iterdir()):
            if f.is_file() and re.fullmatch(r"\d+\.(png|jpe?g|webp)", f.name, re.IGNORECASE):
                f.unlink(missing_ok=True)
        for j, (sc, _w, _img, _dd) in enumerate(chunk, 1):
            seq += 1
            src = pool / f"{seq:04d}.wav"
            if src.is_file():
                shutil.copy2(src, d / "audio" / f"{j:02d}.wav")
            for suf in (".png", ".jpg", ".jpeg", ".webp"):
                ps = pool / f"{seq:04d}{suf}"
                if ps.is_file():
                    shutil.copy2(ps, d / "images" / f"{j:02d}{suf}")
                    break
        (d / "scenes.json").write_text(
            json.dumps([sc for sc, _w, _img, _dd in chunk], ensure_ascii=False, indent=2), encoding="utf-8"
        )
        title = ""
        for m in old_meta:
            if int(m.get("index") or 0) == n:
                title = str(m.get("title") or "")
        meta.append({"index": n, "dir": d.name, "title": title or f"Phan {n}",
                     "scenes": len(chunk), "actual_s": round(s, 2), "target_s": target})
        log(f"[chia part] Phan {n}: {len(chunk)} canh, do lai {s:.1f}s (muc tieu {target:.0f}s)")
    stale = pdir / "_old_parts"
    for d in old_dirs:
        try:
            idx = int(d.name.split("_")[1])
        except Exception:
            continue
        if idx > len(chunks):
            stale.mkdir(exist_ok=True)
            dst = stale / f"{d.name}_{time.strftime('%H%M%S')}"
            try:
                shutil.move(str(d), str(dst))
                log(f"[chia part] Part thua {d.name} -> {dst}")
            except Exception as e:
                log(f"[chia part] Khong chuyen duoc {d.name}: {e}")
    shutil.rmtree(pool, ignore_errors=True)
    write_parts_meta(pdir, meta)
    total_all = sum(s for _c, s in chunks)
    if total_all < target * 0.7:
        log(f"[chia part] LUU Y: tong noi dung chi ~{total_all:.0f}s doc, khong du cho {target:.0f}s/phan. "
            f"Hay tang van ban truyen (dang dung {len(items)} canh) hoac giam 'Thoi luong moi phan'.")
    n_chars = sum(len(str(sc.get("text", ""))) for sc, _w, _img, _d in items)
    if total_dur > 0 and cps > 0:
        measured = n_chars / total_dur
        if abs(measured - cps) > 0.25 * cps:
            log(f"[chia part] Toc do doc thuc do ~{measured:.1f} ky tu/giay (ban dat {cps:.0f}). "
                f"Nen doi o 'Toc do doc' thanh {round(measured)} de uoc luong kich ban chinh xac hon.")


LANG_NAMES = {
    "vi": "Tiếng Việt (Vietnamese)",
    "en": "English",
    "zh": "中文 (Chinese)",
    "ja": "日本語 (Japanese)",
    "ko": "한국어 (Korean)",
    "ru": "Русский (Russian)",
    "th": "ไทย (Thai)",
    "ar": "العربية (Arabic)",
}
VI_STOP = {
    "của", "và", "không", "người", "một", "là", "có", "những", "được", "khi", "thì", "đã",
    "như", "rồi", "nên", "ông", "bà", "cô", "anh", "em", "nó", "họ", "trong", "ngoài",
    "với", "để", "mà", "cho", "từ", "này", "đó", "cũng", "vẫn", "lại", "chỉ",
}
EN_STOP = {
    "the", "and", "was", "were", "of", "to", "in", "that", "he", "she", "it", "they",
    "his", "her", "with", "for", "not", "but", "from", "had", "have", "been", "when",
    "then", "there", "which", "as", "at", "on", "by", "an", "is", "are",
}
VI_MARKED = re.compile(r"[ăâđêôơưĂÂĐÊÔƠƯáàảãạắằẳẵặấầẩẫậéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ]")


def detect_language(text: str, default: str = "vi") -> str:
    """Doan ngon ngu cua van ban (dua tren bang chu + tu dung pho bien)."""
    t = (text or "").strip()
    if not t:
        return default
    if re.search(r"[\u3040-\u30ff]", t):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", t):
        return "ko"
    if re.search(r"[\u4e00-\u9fff]", t):
        return "zh"
    if re.search(r"[\u0400-\u04ff]", t):
        return "ru"
    if re.search(r"[\u0e00-\u0e7f]", t):
        return "th"
    if re.search(r"[\u0600-\u06ff]", t):
        return "ar"
    words = re.findall(r"[^\W\d_]+", t.lower())
    vi_score = len(VI_MARKED.findall(t)) * 2 + sum(1 for w in words if w in VI_STOP)
    en_score = sum(1 for w in words if w in EN_STOP)
    if vi_score >= 3 and vi_score >= en_score:
        return "vi"
    if en_score:
        return "en"
    return "en" if re.search(r"[A-Za-z]", t) else default


def has_lang_evidence(text: str) -> bool:
    """Co dau hieu manh ve ngon ngu khong (chu co dau / bang chu rieng / tu tieng Anh ro rang)."""
    t = text or ""
    if not t.strip():
        return False
    if VI_MARKED.search(t):
        return True
    if re.search(r"[\u0400-\u04ff\u0600-\u06ff\u0e00-\u0e7f\u3040-\u30ff\uac00-\ud7af\u4e00-\u9fff]", t):
        return True
    words = re.findall(r"[^\W\d_]+", t.lower())
    return sum(1 for w in words if w in EN_STOP) >= 2


def read_lang(pdir: Path, scenes: list = None, default: str = "vi") -> str:
    f = pdir / "lang.json"
    if f.is_file():
        try:
            return str(json.loads(f.read_text(encoding="utf-8")).get("lang") or default)
        except Exception:
            pass
    if scenes:
        joined = " ".join(str(s.get("text", "")) for s in scenes)
        return detect_language(joined, default)
    return default


def write_lang(pdir: Path, lang: str, source: str) -> None:
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "lang.json").write_text(
        json.dumps({"lang": lang, "source": source}, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def parse_book(content: str) -> list:
    """Doc output LLM: {"parts":[{title,scenes}]} hoac array canh cu. Tra ve [{title,scenes}]."""
    book = []
    raw = None
    i, j = content.find("{"), content.rfind("}")
    if i >= 0 and j > i:
        try:
            raw = json.loads(content[i : j + 1])
        except Exception:
            raw = None
    if raw is None:
        i, j = content.find("["), content.rfind("]")
        if i >= 0 and j > i:
            try:
                raw = json.loads(content[i : j + 1])
            except Exception:
                raw = None
    if raw is None:
        return []

    def clean_scenes(lst) -> list:
        out = []
        for sc in lst or []:
            if isinstance(sc, dict) and str(sc.get("text", "")).strip():
                out.append({
                    "text": str(sc["text"]).strip(),
                    "prompt": str(sc.get("prompt", "")).strip(),
                })
        return out

    if isinstance(raw, dict):
        for k, p in enumerate(raw.get("parts") or [], 1):
            if isinstance(p, dict):
                scenes = clean_scenes(p.get("scenes"))
                if scenes:
                    book.append({"title": str(p.get("title") or f"Phan {k}"), "scenes": scenes})
            elif isinstance(p, list):
                scenes = clean_scenes(p)
                if scenes:
                    book.append({"title": f"Phan {k}", "scenes": scenes})
    elif isinstance(raw, list):
        if raw and isinstance(raw[0], dict) and "scenes" in raw[0]:
            for k, p in enumerate(raw, 1):
                scenes = clean_scenes(p.get("scenes"))
                if scenes:
                    book.append({"title": str(p.get("title") or f"Phan {k}"), "scenes": scenes})
        else:
            scenes = clean_scenes(raw)
            if scenes:
                book.append({"title": "Phan 1", "scenes": scenes})
    return book


def split_into_parts(scenes: list, parts_cfg: dict) -> list:
    """Khong co AI: chia canh theo muc tieu THOI LUONG (so part chi la goi y)."""
    seconds = float(parts_cfg.get("seconds") or 60)
    cps = float(parts_cfg.get("cps") or 14)
    limit = seconds * cps
    chunks, cur, cur_len = [], [], 0
    for sc in scenes:
        n = len(str(sc.get("text", "")))
        if cur and cur_len + n > limit:
            chunks.append(cur)
            cur, cur_len = [], 0
        cur.append(sc)
        cur_len += n
    if cur:
        chunks.append(cur)
    n_want = int(parts_cfg.get("count") or 0)
    if n_want > 0 and scenes:
        total = sum(len(str(sc.get("text", ""))) for sc in scenes)
        est_s = total / max(1.0, cps)
        lo, hi = n_want * seconds * 0.6, n_want * seconds * 1.5
        if len(chunks) != n_want:
            if lo <= est_s <= hi:
                per = max(1, len(scenes) // n_want)
                chunks = [scenes[k * per:(k + 1) * per] for k in range(n_want - 1)]
                chunks.append(scenes[(n_want - 1) * per:])
                chunks = [c for c in chunks if c]
                log(f"[chia part] Chia dung {n_want} phan theo yeu cau.")
            else:
                log(f"[chia part] Vat lieu ~{est_s:.0f}s doc, khong khop {n_want} phan x {seconds:.0f}s "
                    f"-> uu tien THOI LUONG, chia thanh {len(chunks)} phan.")
    return [{"title": f"Phan {k}", "scenes": c} for k, c in enumerate(chunks, 1)]


def simple_split(story: str, max_chars: int = 220) -> list:
    """Chia truyen thanh canh theo cau (khong can AI). Prompt = chinh cau do."""
    import re

    parts = re.split(r"(?<=[.!?\u2026])\s+", story.strip())
    chunks = []
    cur = ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if cur and len(cur) + 1 + len(p) > max_chars:
            chunks.append(cur)
            cur = p
        else:
            cur = (cur + " " + p).strip()
    if cur:
        chunks.append(cur)
    return [{"text": c, "prompt": c} for c in chunks]


def build_prompt(cfg: dict) -> str:
    """Prompt tom tat de dan vao Gemini web (khong can API key)."""
    story = (cfg.get("story") or "").strip()
    if not story:
        raise RuntimeError("Chua nhap van ban truyen o o 'Van ban truyen'.")
    n = int((cfg.get("llm") or {}).get("scene_count") or 0)
    hint = f" So canh mong muon: {n}." if n > 0 else ""
    extra = (cfg.get("prompt_extra") or "").strip()
    extra_block = f"\n\nYEU CAU RIENG CUA NGUOI DUNG (uu tien cao nhat, phai tuan thu):\n{extra}" if extra else ""
    lang = detect_language(story)
    return (
        script_system(cfg.get("parts") or {})
        + extra_block
        + "\n\n---\n"
        + f"Ngon ngu cua van ban goc: {LANG_NAMES.get(lang, lang)}. Hay viet 'text' bang chinh ngon ngu nay."
        + hint
        + "\n\nVAN BAN GOC:\n" + story
        + "\n\nCHI TRA VE JSON, KHONG giai thich, KHONG dung ``` ."
    )


def apply_book(cfg: dict, pdir: Path, book: list, source: str) -> dict:
    """Ghi book (da parse) vao du an: chia part hoac scenes.json, tu nhan ngon ngu."""
    story = (cfg.get("story") or "").strip()
    lang = detect_language(story) if story else "vi"
    all_text = " ".join(sc["text"] for p in book for sc in p["scenes"])
    out_lang = detect_language(all_text, lang)
    final_lang = out_lang if (out_lang != lang and has_lang_evidence(all_text)) else lang
    pdir.mkdir(parents=True, exist_ok=True)
    if story and not (pdir / TITLE_STAMP).exists():
        (pdir / TITLE_STAMP).write_text(story_hash(story), encoding="utf-8")
    if parts_enabled(cfg) or len(book) > 1:
        meta = write_book(pdir, book, final_lang, source)
        n_sc = sum(m["scenes"] for m in meta)
        write_script_rst_all(cfg, pdir)
        set_stage("script", "done", f"{len(meta)} phan / {n_sc} canh ({final_lang})")
        log(f"[kich ban] OK ({source}): {len(meta)} phan, tong {n_sc} canh -> {pdir}")
        return {"mode": "parts", "parts": len(meta), "scenes": n_sc, "lang": final_lang, "dir": str(pdir)}
    clean = book[0]["scenes"]
    (pdir / "scenes.json").write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    write_lang(pdir, final_lang, source)
    write_script_rst(pdir, cfg)
    set_stage("script", "done", f"{len(clean)} canh ({final_lang}) -> scenes.json")
    log(f"[kich ban] OK ({source}): {len(clean)} canh ({final_lang}) -> {pdir / 'scenes.json'}")
    return {"mode": "single", "parts": 1, "scenes": len(clean), "lang": final_lang, "dir": str(pdir)}


def stage_script(cfg: dict, pdir: Path) -> None:
    set_stage("script", "running")
    scenes_path = pdir / "scenes.json"
    # kich ban da dan tay tu Gemini web -> dung ngay, khong chia lai
    if cfg.get("script_source") == "gemini-web":
        dirs = list_part_dirs(pdir)
        if dirs:
            n = sum(len(json.loads((d / "scenes.json").read_text(encoding="utf-8"))) for d in dirs)
            set_stage("script", "skipped", f"dung {len(dirs)} phan da dan tu Gemini ({n} canh)")
            log(f"[kich ban] Bo qua: dung {len(dirs)} phan da dan tu Gemini web.")
            return
        if scenes_path.exists():
            n = len(json.loads(scenes_path.read_text(encoding="utf-8")))
            set_stage("script", "skipped", f"dung scenes.json da dan tu Gemini ({n} canh)")
            log(f"[kich ban] Bo qua: dung scenes.json da dan tu Gemini web.")
            return
    llm = cfg["llm"]
    story = (cfg.get("story") or "").strip()
    lang = detect_language(story) if story else "vi"
    if not llm.get("enabled"):
        # Uu tien van ban truyen nguoi dung dang nhap; scenes.json cu chi dung khi o truyen trong
        if story and cfg.get("auto_split", True):
            if parts_enabled(cfg) and list_part_dirs(pdir):
                log("[kich ban] Van ban truyen moi nhap -> chia lai tu dau (bo qua part_* cu).")
            elif scenes_path.exists():
                log("[kich ban] Van ban truyen moi nhap -> chia lai tu van ban (bo qua scenes.json cu).")
            scenes = simple_split(story)
            if not scenes:
                raise RuntimeError("Van ban truyen rong, khong chia duoc canh.")
            pdir.mkdir(parents=True, exist_ok=True)
            if parts_enabled(cfg):
                book = split_into_parts(scenes, cfg.get("parts") or {})
                meta = write_book(pdir, book, lang, "detected")
                set_stage("script", "done", f"{len(meta)} phan (tu chia, khong dung AI)")
                log(f"[kich ban] Khong bat AI -> tu chia {len(scenes)} canh thanh {len(meta)} phan.")
                for m in meta:
                    log(f"[kich ban] {m['title']}: {m['scenes']} canh -> {m['dir']}/scenes.json")
            else:
                scenes_path.write_text(json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8")
                write_lang(pdir, lang, "detected")
                set_stage("script", "done", f"{len(scenes)} canh (tu chia, khong dung AI)")
                log(f"[kich ban] Khong bat AI -> tu chia thanh {len(scenes)} canh theo cau.")
            log(f"[kich ban] Ngon ngu phat hien: {LANG_NAMES.get(lang, lang)} -> ghi lang.json")
            log("[kich ban] Luu y: che do nay KHONG tom tat, prompt anh = nguyen cau goc (chat luong thap hon).")
            log("[kich ban] Canh duoc chia lai -> can tao lai audio/anh (hoac bam 'Tao media tam' de thu nhanh).")
            return
        existing_parts = list_part_dirs(pdir)
        if parts_enabled(cfg) and existing_parts:
            n = sum(len(json.loads((d / "scenes.json").read_text(encoding="utf-8"))) for d in existing_parts)
            set_stage("script", "skipped", f"dung {len(existing_parts)} phan co san ({n} canh)")
            log(f"[kich ban] Bo qua: dung {len(existing_parts)} phan co san (tong {n} canh).")
            return
        if scenes_path.exists():
            n = len(json.loads(scenes_path.read_text(encoding="utf-8")))
            if parts_enabled(cfg):
                book = split_into_parts(json.loads(scenes_path.read_text(encoding="utf-8")), cfg.get("parts") or {})
                meta = write_book(pdir, book, lang, "existing-scenes")
                set_stage("script", "done", f"{len(meta)} phan (tu scenes.json co san)")
                log(f"[kich ban] O van ban truyen dang trong -> chia {n} canh co san thanh {len(meta)} phan.")
                return
            set_stage("script", "skipped", f"dung scenes.json co san ({n} canh)")
            log(f"[kich ban] Bo qua: dung file scenes.json co san ({n} canh).")
            return
        raise RuntimeError(
            "Chua co scenes.json va chua bat AI. Hay: (1) bat 'Soan kich ban bang AI' va nhap API key, "
            "hoac (2) bat 'Tu chia canh khi khong co AI' va dan van ban truyen, "
            "hoac (3) dat san file scenes.json trong thu muc du an."
        )
    if not story:
        raise RuntimeError("Chua nhap van ban truyen o o 'Van ban truyen'.")
    key = (llm.get("api_key") or "").strip()
    host = urlparse(llm.get("base_url", "")).hostname or ""
    is_local = is_local_host(host)
    if not key and not is_local:
        raise RuntimeError(
            "Chua nhap API key cho LLM. Neu model chay tren chinh may ban (Ollama, LM Studio...) "
            "thi de trong key; neu dung dich vu ngoai (DeepSeek/OpenAI) thi hay dan key vao."
        )
    n_scenes = int(llm.get("scene_count") or 0)
    hint = f" So canh mong muon: {n_scenes}." if n_scenes > 0 else ""
    lang_hint = f"Ngon ngu cua van ban goc: {LANG_NAMES.get(lang, lang)}. Hay viet 'text' bang chinh ngon ngu nay."
    extra = (cfg.get("prompt_extra") or "").strip()
    extra_block = f"\n\nYEU CAU RIENG CUA NGUOI DUNG (uu tien cao nhat):\n{extra}" if extra else ""
    log(f"[kich ban] Ngon ngu phat hien: {LANG_NAMES.get(lang, lang)} ({lang})")
    log(f"[kich ban] Goi LLM {llm.get('model')} tai {llm.get('base_url')} ...")
    payload = {
        "model": llm.get("model"),
        "temperature": 0.7,
        "messages": [
            {"role": "system", "content": script_system(cfg.get("parts") or {})},
            {"role": "user", "content": lang_hint + hint + extra_block + "\n\nVAN BAN GOC:\n" + story},
        ],
    }
    url = llm.get("base_url", "").rstrip("/") + "/chat/completions"
    headers = {"Authorization": "Bearer " + key} if key else {}
    try:
        resp = http_json(url, payload, headers, timeout=180)
    except HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        hint = {
            401: "API key sai hoac het han",
            402: "Tai khoan het tien",
            429: "Bi gioi han so lan goi, thu lai sau",
            404: "Sai Base URL (phai ket thuc bang /v1)",
        }.get(e.code, "")
        raise RuntimeError(f"LLM tra loi HTTP {e.code} {('- ' + hint) if hint else ''}: {detail}") from None
    except URLError as e:
        if is_local and cfg.get("auto_split", True) and story:
            log(f"[kich ban] Khong ket noi duoc LLM local ({e.reason}) -> tu chia canh theo cau.")
            scenes = simple_split(story)
            pdir.mkdir(parents=True, exist_ok=True)
            if parts_enabled(cfg):
                meta = write_book(pdir, split_into_parts(scenes, cfg.get("parts") or {}), lang, "detected")
                set_stage("script", "done", f"{len(meta)} phan (tu chia, AI khong ket noi duoc)")
            else:
                scenes_path.write_text(json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8")
                write_lang(pdir, lang, "detected")
                set_stage("script", "done", f"{len(scenes)} canh (tu chia, AI khong ket noi duoc)")
            return
        raise RuntimeError(
            f"Khong ket noi duoc LLM tai {url} ({e.reason}). "
            "Kiem tra service da chay chua / URL co dung khong / co can proxy khong."
        ) from None
    content = resp["choices"][0]["message"]["content"]
    book = parse_book(content)
    if not book:
        raise RuntimeError("LLM khong tra ve JSON kich ban hop le.")
    all_text = " ".join(sc["text"] for p in book for sc in p["scenes"])
    out_lang = detect_language(all_text, lang)
    final_lang = lang
    if out_lang != lang:
        if has_lang_evidence(all_text):
            final_lang = out_lang
            log(f"[kich ban] Chu y: van ban goc la {lang} nhung kich ban la {out_lang} "
                f"-> dung {out_lang} cho giong doc. Kiem tra lai prompt LLM.")
        else:
            log(f"[kich ban] Kich ban khong co dau hieu ngon ngu ro rang -> giu {lang} theo van ban goc.")
    pdir.mkdir(parents=True, exist_ok=True)
    if parts_enabled(cfg) or len(book) > 1:
        meta = write_book(pdir, book, final_lang)
        n_sc = sum(m["scenes"] for m in meta)
        for m in meta:
            log(f"[kich ban] {m['title']}: {m['scenes']} canh -> {m['dir']}/scenes.json")
        set_stage("script", "done", f"{len(meta)} phan / {n_sc} canh ({final_lang})")
        log(f"[kich ban] OK: {len(meta)} phan, tong {n_sc} canh ({LANG_NAMES.get(final_lang, final_lang)}).")
        return
    clean = book[0]["scenes"]
    scenes_path.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    write_lang(pdir, final_lang, "llm-output")
    set_stage("script", "done", f"{len(clean)} canh ({final_lang}) -> scenes.json")
    log(f"[kich ban] OK: {len(clean)} canh ({LANG_NAMES.get(final_lang, final_lang)}) da ghi vao scenes.json")


def stage_tts(cfg: dict, pdir: Path) -> None:
    """Tao giong doc cho 1 thu muc (part hoac ca du an)."""
    pdir = Path(pdir)
    set_stage("tts", "running")
    tts = cfg["tts"]
    scenes = json.loads((pdir / "scenes.json").read_text(encoding="utf-8"))
    adir = pdir / "audio"
    adir.mkdir(parents=True, exist_ok=True)
    if not tts.get("enabled"):
        existing = sorted(p.name for p in adir.glob("*.wav"))
        if existing:
            set_stage("tts", "skipped", f"dung {len(existing)} file wav co san")
            log(f"[giong doc] Bo qua: dung {len(existing)} file wav co san.")
        else:
            set_stage("tts", "skipped", "chua bat GPT-SoVITS, bo qua")
            log("[giong doc] Bo qua: GPT-SoVITS chua bat (se loi o buoc dong goi neu thieu wav).")
        return
    raw_ref = (tts.get("ref_audio") or "").strip()
    existing = sorted(adir.glob("*.wav"))
    if not raw_ref or not Path(raw_ref).is_file():
        if len(existing) >= len(scenes):
            set_stage("tts", "skipped", f"dung {len(existing)} file wav co san")
            log(f"[giong doc] Bo qua: dung {len(existing)} file wav co san.")
            return
        raise RuntimeError(
            "Chua chon file giong mau cho GPT-SoVITS (o 'File giong mau' trong phan 'Tao giong doc')."
        )
    base = tts.get("base_url", "").rstrip("/")
    cfg_lang = (tts.get("text_lang") or "auto").strip().lower()
    if cfg_lang in ("", "auto"):
        text_lang = read_lang(pdir, scenes, "vi")
        log(f"[giong doc] Ngon ngu doc (tu dong): {LANG_NAMES.get(text_lang, text_lang)}")
    else:
        text_lang = cfg_lang
    if text_lang not in ("vi", "en", "zh", "ja", "ko", "yue", "auto"):
        log(f"[giong doc] GPT-SoVITS khong ho tro '{text_lang}' -> dung 'auto'.")
        text_lang = "auto"
    total = len(scenes)
    for idx, sc in enumerate(scenes, 1):
        if STOP_EVENT.is_set():
            raise RuntimeError("Da dung theo yeu cau.")
        out = adir / f"{idx:02d}.wav"
        params = {
            "text": sc["text"],
            "text_lang": text_lang,
            "ref_audio_path": tts.get("ref_audio", ""),
            "prompt_lang": tts.get("prompt_lang", "vi"),
            "prompt_text": tts.get("prompt_text", ""),
            "streaming_mode": "false",
            "media_type": "wav",
        }
        url = base + "/tts?" + urlencode(params)
        log(f"[giong doc] Canh {idx}/{total} ...")
        with urlopen(Request(url), timeout=300) as r:
            data = r.read()
        if not data or data[:4] not in (b"RIFF", b"OggS"):
            raise RuntimeError(f"GPT-SoVITS tra ve du lieu khong phai audio (canh {idx}).")
        out.write_bytes(data)
        set_stage("tts", "running", f"{idx}/{total} canh")
    set_stage("tts", "done", f"{total} file wav")
    log(f"[giong doc] OK: {total} file wav da tao.")


def _fill(obj, mapping: dict):
    if isinstance(obj, dict):
        return {k: _fill(v, mapping) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_fill(v, mapping) for v in obj]
    if isinstance(obj, str):
        s = obj
        for key, val in mapping.items():
            s = s.replace("{{" + key + "}}", str(val))
        return s
    return obj


def stage_images(cfg: dict, pdir: Path) -> None:
    set_stage("images", "running")
    img = cfg["image"]
    scenes = json.loads((pdir / "scenes.json").read_text(encoding="utf-8"))
    idir = pdir / "images"
    idir.mkdir(parents=True, exist_ok=True)
    if not img.get("enabled"):
        existing = sorted(p.name for p in idir.glob("*.png"))
        if existing:
            set_stage("images", "skipped", f"dung {len(existing)} anh co san")
            log(f"[ve tranh] Bo qua: dung {len(existing)} anh co san.")
        else:
            set_stage("images", "skipped", "chua bat ComfyUI, bo qua")
            log("[ve tranh] Bo qua: ComfyUI chua bat (se loi o buoc dong goi neu thieu anh).")
        return
    raw_wf = (img.get("workflow_file") or "").strip()
    existing = sorted(idir.glob("*.png"))
    if not raw_wf or not Path(raw_wf).is_file():
        if len(existing) >= len(scenes):
            set_stage("images", "skipped", f"dung {len(existing)} anh co san")
            log(f"[ve tranh] Bo qua: dung {len(existing)} anh co san.")
            return
        raise RuntimeError(
            "Chua chon file workflow ComfyUI (o 'File workflow' trong phan 'Ve tranh bang AI'). "
            "File .json phai xuat tu ComfyUI o dinh dang API."
        )
    wf_path = Path(raw_wf)
    workflow = json.loads(wf_path.read_text(encoding="utf-8"))
    base = img.get("base_url", "").rstrip("/")
    total = len(scenes)
    seed0 = int(img.get("seed") or 0)
    for idx, sc in enumerate(scenes, 1):
        if STOP_EVENT.is_set():
            raise RuntimeError("Da dung theo yeu cau.")
        log(f"[ve tranh] Canh {idx}/{total} ...")
        wf = _fill(workflow, {
            "PROMPT": sc.get("prompt", ""),
            "SEED": seed0 + idx if seed0 else 0,
            "PREFIX": f"scene_{idx:02d}",
        })
        client_id = uuid.uuid4().hex
        resp = http_json(base + "/prompt", {"prompt": wf, "client_id": client_id}, timeout=60)
        pid = resp.get("prompt_id")
        if not pid:
            raise RuntimeError("ComfyUI khong tra ve prompt_id.")
        images = None
        for _ in range(1200):
            if STOP_EVENT.is_set():
                raise RuntimeError("Da dung theo yeu cau.")
            hist = http_json(base + "/history/" + pid, timeout=60)
            entry = hist.get(pid) or {}
            outs = entry.get("outputs") or {}
            for node in outs.values():
                if node.get("images"):
                    images = node["images"]
                    break
            if images:
                break
            time.sleep(0.5)
        if not images:
            raise RuntimeError(f"ComfyUI khong tra ve anh (canh {idx}).")
        im = images[0]
        q = urlencode({"filename": im.get("filename", ""), "subfolder": im.get("subfolder", ""), "type": im.get("type", "output")})
        with urlopen(base + "/view?" + q, timeout=120) as r:
            data = r.read()
        (idir / f"{idx:02d}.png").write_bytes(data)
        set_stage("images", "running", f"{idx}/{total} canh")
    set_stage("images", "done", f"{total} anh")
    log(f"[ve tranh] OK: {total} anh da tao.")


def stage_draft(cfg: dict, pdir: Path, draft_name: str = "") -> dict:
    pdir = Path(pdir)
    set_stage("draft", "running", pdir.name)
    cmd = [
        sys.executable, str(HERE / "draft_builder.py"),
        "--project-dir", str(pdir),
        "--width", str(cfg.get("width", 1080)),
        "--height", str(cfg.get("height", 1920)),
        "--fps", str(cfg.get("fps", 30)),
        "--zoom-start", str(cfg.get("zoom_start", 1.0)),
        "--zoom-end", str(cfg.get("zoom_end", 1.10)),
    ]
    name = draft_name or str(cfg.get("draft_name") or "").strip() or pretty_name(pdir)
    if name:
        cmd += ["--draft-name", name]
    if cfg.get("output_dir"):
        cmd += ["--output-dir", str(cfg["output_dir"])]
    if cfg.get("replace", True):
        cmd += ["--replace"]
    rc = run_cmd(cmd, HERE, "draft")
    if rc != 0:
        raise RuntimeError(f"draft_builder thoat voi ma loi {rc}")
    srt = pdir / "subtitles.srt"
    res = {
        "project_dir": str(pdir),
        "draft_name": name or pdir.name,
        "output_dir": str(cfg.get("output_dir") or "thu muc Projects cua CapCut"),
        "srt": str(srt) if srt.exists() else "",
    }
    return res


def part_title(root: Path, d: Path) -> str:
    try:
        idx = int(d.name.split("_")[1])
    except Exception:
        return d.name
    for m in read_parts_meta(root).get("parts") or []:
        if int(m.get("index") or 0) == idx:
            return str(m.get("title") or d.name)
    return d.name


def stage_tts_all(cfg: dict, root: Path) -> None:
    dirs = list_part_dirs(root)
    for k, d in enumerate(dirs, 1):
        log(f"[giong doc] --- Phan {k}/{len(dirs)}: {part_title(root, d)} ---")
        stage_tts(cfg, d)
    rebalance_parts(cfg, root)
    n_wav = sum(len(list((d / "audio").glob("*.wav"))) for d in list_part_dirs(root))
    set_stage("tts", "done", f"{n_wav} file wav / {len(list_part_dirs(root))} phan")


def stage_images_all(cfg: dict, root: Path) -> None:
    dirs = list_part_dirs(root)
    for k, d in enumerate(dirs, 1):
        log(f"[ve tranh] --- Phan {k}/{len(dirs)}: {part_title(root, d)} ---")
        stage_images(cfg, d)
    n_img = sum(len(list((d / "images").glob("*.png"))) + len(list((d / "images").glob("*.jpg")))
                for d in list_part_dirs(root))
    set_stage("images", "done", f"{n_img} anh / {len(list_part_dirs(root))} phan")


def pretty_name(pdir: Path) -> str:
    """Ten hien thi: bo duoi _hash8 do thu muc truyen tu sinh."""
    import re

    n = pdir.name
    return re.sub(r"_[0-9a-f]{8}$", "", n) or n


def stage_draft_all(cfg: dict, root: Path) -> list:
    dirs = list_part_dirs(root)
    base = str(cfg.get("draft_name") or "").strip() or pretty_name(root)
    out = []
    for k, d in enumerate(dirs, 1):
        name = f"{base} - P{k}" if len(dirs) > 1 else base
        log(f"[dong goi] --- Phan {k}/{len(dirs)}: {name} ---")
        set_stage("draft", "running", f"{k}/{len(dirs)} phan")
        res = stage_draft(cfg, d, name)
        res["title"] = part_title(root, d)
        res["index"] = k
        out.append(res)
    set_stage("draft", "done", f"{len(out)} draft")
    return out


# ----------------------------------------------------------------------------- worker
def job_worker(cfg: dict) -> None:
    pdir = resolve_project_dir(cfg)
    try:
        pdir.mkdir(parents=True, exist_ok=True)
        stamp = pdir / TITLE_STAMP
        if (cfg.get("story") or "").strip() and not stamp.exists():
            stamp.write_text(story_hash(cfg["story"]), encoding="utf-8")
        log(f"=== BAT DAU: {pdir} ===")
        stage_script(cfg, pdir)
        if STOP_EVENT.is_set():
            raise RuntimeError("Da dung theo yeu cau.")
        # Buoc nao dang tat thi tao media TAM (im lang / anh mau) de van ra duoc draft
        tts_on = bool((cfg.get("tts") or {}).get("enabled"))
        img_on = bool((cfg.get("image") or {}).get("enabled"))
        if parts_enabled(cfg) and list_part_dirs(pdir):
            dirs = list_part_dirs(pdir)
            log(f"=== CHIA PART: {len(dirs)} phan -> moi phan 1 draft/video rieng ===")
            if not tts_on:
                n_a, _ = fill_missing_media_all(cfg, pdir, do_audio=True, do_image=False)
                if n_a:
                    log(f"[he thong] Chua bat tao giong doc -> tao {n_a} file audio IM LANG (media tam) de do thoi luong.")
            stage_tts_all(cfg, pdir)
            if STOP_EVENT.is_set():
                raise RuntimeError("Da dung theo yeu cau.")
            if not img_on:
                _, n_i = fill_missing_media_all(cfg, pdir, do_audio=False, do_image=True)
                if n_i:
                    log(f"[he thong] Chua bat ve tranh -> tao {n_i} anh TAM (chi de xem bo cuc/thoi luong).")
            stage_images_all(cfg, pdir)
            if STOP_EVENT.is_set():
                raise RuntimeError("Da dung theo yeu cau.")
            results = stage_draft_all(cfg, pdir)
            with LOCK:
                STATE["result"] = {
                    "project_dir": str(pdir),
                    "output_dir": str(cfg.get("output_dir") or "thu muc Projects cua CapCut"),
                    "parts": results,
                }
        else:
            if not (tts_on and img_on):
                n_a, n_i = fill_missing_media_all(cfg, pdir, do_audio=not tts_on, do_image=not img_on)
                if n_a or n_i:
                    log(f"[he thong] Media tam: {n_a} audio im lang, {n_i} anh mau (buoc tuong ung dang tat).")
            stage_tts(cfg, pdir)
            if STOP_EVENT.is_set():
                raise RuntimeError("Da dung theo yeu cau.")
            stage_images(cfg, pdir)
            if STOP_EVENT.is_set():
                raise RuntimeError("Da dung theo yeu cau.")
            res = stage_draft(cfg, pdir)
            set_stage("draft", "done", "draft da tao")
            with LOCK:
                STATE["result"] = res
        with LOCK:
            STATE["state"] = "done"
            STATE["finished_at"] = time.time()
        try:
            rsts = write_script_rst_all(cfg, pdir)
            if rsts:
                with LOCK:
                    if isinstance(STATE.get("result"), dict):
                        STATE["result"]["rst"] = [str(x) for x in rsts]
        except Exception as e:  # noqa: BLE001
            log(f"[kich ban] Khong ghi duoc file .rst: {e}")
        log("=== HOAN TAT ===")
    except Exception as e:  # noqa: BLE001
        stopped = STOP_EVENT.is_set()
        with LOCK:
            STATE["state"] = "stopped" if stopped else "error"
            STATE["finished_at"] = time.time()
        if stopped:
            log("[he thong] Da dung theo yeu cau.")
        else:
            log("[LOI] " + str(e))
        for k in STEP_NAMES:
            with LOCK:
                if STATE["stages"][k]["status"] == "running":
                    STATE["stages"][k]["status"] = "skipped" if stopped else "error"
                    STATE["stages"][k]["note"] = "da dung" if stopped else str(e)[:200]


def write_silent_wav(path: Path, seconds: float, rate: int = 22050) -> None:
    import wave

    n = max(1, int(rate * seconds))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * n)


def write_solid_png(path: Path, w: int, h: int, rgb: tuple) -> None:
    import struct
    import zlib

    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    blob = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
    path.write_bytes(blob)


def write_placeholder_png(path: Path, w: int, h: int, idx: int, total: int, text: str) -> None:
    """Anh tam de xem truoc: nen gradient + so canh + loi thoai (khong can AI)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        write_solid_png(path, w, h, (26, 42, 74))
        return

    tops = [(20, 30, 58), (58, 24, 34), (18, 52, 44), (56, 42, 20), (36, 22, 56), (18, 44, 56)]
    bots = [(58, 74, 116), (112, 58, 72), (46, 104, 88), (112, 92, 52), (84, 62, 120), (48, 96, 116)]
    t, b = tops[(idx - 1) % len(tops)], bots[(idx - 1) % len(bots)]
    img = Image.new("RGB", (w, h), t)
    d = ImageDraw.Draw(img)
    for y in range(h):
        k = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=(int(t[0] + (b[0] - t[0]) * k),
                                       int(t[1] + (b[1] - t[1]) * k),
                                       int(t[2] + (b[2] - t[2]) * k)))
    fonts = "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"

    def font(size: int):
        for f in fonts:
            try:
                return ImageFont.truetype(f, size)
            except Exception:
                continue
        return ImageFont.load_default()

    f_num, f_body, f_tag = font(max(28, w // 9)), font(max(20, w // 26)), font(max(16, w // 46))
    margin = int(w * 0.09)
    d.text((margin, margin), f"{idx}/{total}", font=f_num, fill=(255, 255, 255))
    d.text((margin + f_num.getlength(f"{idx}/{total}") + w // 30, margin + w // 22),
           "ANH TAM - chua co AI ve", font=f_tag, fill=(235, 205, 140))

    wrap, words, lines = w - margin * 2, text.split(), []
    cur = ""
    for wd in words:
        cand = (cur + " " + wd).strip()
        if f_body.getlength(cand) <= wrap:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = wd
    if cur:
        lines.append(cur)
    lines = lines[:9]

    lh = int(f_body.size * 1.45)
    y0 = h - margin - lh * len(lines)
    strip_h = max(1, h - y0 + margin // 2)
    band = Image.new("RGBA", (w, strip_h), (10, 12, 20, 150))
    base = img.convert("RGBA")
    base.alpha_composite(band, (0, max(0, y0 - margin // 4)))
    img = base.convert("RGB")
    d = ImageDraw.Draw(img)
    for n, ln in enumerate(lines):
        d.text((margin, y0 + n * lh), ln, font=f_body, fill=(240, 240, 245))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")


def fill_missing_media(pdir: Path, width: int = 1080, height: int = 1920,
                       do_audio: bool = True, do_image: bool = True) -> tuple:
    """Tao audio im lang + anh tam cho moi canh con thieu (che do thu nhanh)."""
    scenes = json.loads((pdir / "scenes.json").read_text(encoding="utf-8"))
    adir, idir = pdir / "audio", pdir / "images"
    adir.mkdir(parents=True, exist_ok=True)
    idir.mkdir(parents=True, exist_ok=True)
    n_audio = n_img = 0
    for i, sc in enumerate(scenes, 1):
        text = str(sc.get("text", ""))
        wav = adir / f"{i:02d}.wav"
        if do_audio and not wav.exists():
            write_silent_wav(wav, max(2.0, len(text) / 14.0))
            n_audio += 1
        png = idir / f"{i:02d}.png"
        if do_image and not png.exists():
            write_placeholder_png(png, width, height, i, len(scenes), text)
            n_img += 1
    return n_audio, n_img


def fill_missing_media_all(cfg: dict, root: Path, do_audio: bool = True, do_image: bool = True) -> tuple:
    """Nhu fill_missing_media nhung chay cho moi part (neu dang chia part)."""
    dirs = list_part_dirs(root) if (parts_enabled(cfg) and list_part_dirs(root)) else [root]
    na = ni = 0
    for d in dirs:
        if not (d / "scenes.json").is_file():
            continue
        a, i = fill_missing_media(d, int(cfg.get("width") or 1080), int(cfg.get("height") or 1920),
                                  do_audio=do_audio, do_image=do_image)
        na += a
        ni += i
    return na, ni


def prepare_cfg(cfg: dict) -> dict:
    """Chot chan o phia server: tu tat cac buoc AI chua cau hinh duoc."""
    parts = cfg.get("parts")
    if isinstance(parts, dict):
        try:
            n_want = int(parts.get("count") or 0)
        except Exception:
            n_want = 0
        if n_want > 0 and not parts.get("enabled"):
            parts["enabled"] = True
            log(f"[he thong] Ban nhap So phan = {n_want} -> tu bat che do chia phan.")
        if parts.get("enabled"):
            log(f"[he thong] Che do chia phan: muc tieu {float(parts.get('seconds') or 60):.0f}s/phan, "
                f"{'so phan ' + str(n_want) if n_want > 0 else 'AI tu chia so phan'}.")
    llm = cfg.get("llm") or {}
    if llm.get("enabled"):
        base = (llm.get("base_url") or "").strip()
        host = urlparse(base).hostname or ""
        if is_local_host(host) and not probe(base, 0.8):
            llm["enabled"] = False
            cfg["llm"] = llm
            log("[he thong] Khong thay model AI local/mang LAN tai " + base + " -> tu tat AI, dung che do tu chia canh.")
            if (cfg.get("story") or "").strip() and cfg.get("auto_split", True):
                log("[he thong] Se tu chia canh theo cau (chat luong prompt thap hon khi dung AI).")
    img = cfg.get("image")
    if isinstance(img, dict) and img.get("enabled"):
        wf = (img.get("workflow_file") or "").strip()
        if not wf or not Path(wf).is_file():
            img["enabled"] = False
            log("[he thong] Chua chon file workflow ComfyUI -> tat buoc ve tranh.")
    tts = cfg.get("tts")
    if isinstance(tts, dict) and tts.get("enabled"):
        ra = (tts.get("ref_audio") or "").strip()
        if not ra or not Path(ra).is_file():
            tts["enabled"] = False
            log("[he thong] Chua chon file giong mau GPT-SoVITS -> tat buoc tao giong doc.")
    return cfg


def start_job(cfg: dict) -> tuple[bool, str]:
    with LOCK:
        if STATE["state"] in ("running", "stopping"):
            return False, "Dang chay mot tien trinh khac."
        STOP_EVENT.clear()
        STATE["state"] = "running"
        STATE["stages"] = {k: {"status": "pending", "note": ""} for k in STEP_NAMES}
        STATE["logs"] = []
        STATE["result"] = None
        STATE["started_at"] = time.time()
        STATE["finished_at"] = None
    cfg = prepare_cfg(cfg)
    try:
        save_config(cfg)
    except Exception:
        pass
    threading.Thread(target=job_worker, args=(cfg,), daemon=True).start()
    return True, "ok"


def stop_job() -> None:
    global CURRENT_PROC
    with LOCK:
        if STATE["state"] not in ("running",):
            return
        STATE["state"] = "stopping"
    STOP_EVENT.set()
    log("[he thong] Nhan lenh DUNG - se dung sau buoc hien tai ...")
    p = CURRENT_PROC
    if p is not None and p.poll() is None:
        try:
            p.terminate()
        except Exception:
            pass


# ----------------------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "StoryVideoTool/1.0"

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):  # noqa: N802
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE.replace("__BUILD__", BUILD).encode("utf-8"), "text/html; charset=utf-8")
        elif self.path == "/api/config":
            self._json(load_config())
        elif self.path == "/api/status":
            self._json(snapshot())
        elif self.path == "/api/detect":
            self._json(detect_services())
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        if self.path == "/api/config":
            cfg = load_config()
            old_story = cfg.get("story") or ""
            body = self._body()
            for k, v in body.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
            if (cfg.get("story") or "") != old_story:
                cfg["script_source"] = ""   # truyen doi -> chia lai, bo kich ban da dan
            save_config(cfg)
            self._json({"ok": True})
        elif self.path == "/api/start":
            body = self._body()
            cfg = load_config()
            for k, v in body.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
            save_config(cfg)
            ok, msg = start_job(cfg)
            self._json({"ok": ok, "msg": msg}, 200 if ok else 409)
        elif self.path == "/api/stop":
            stop_job()
            self._json({"ok": True})
        elif self.path == "/api/sample":
            cfg = load_config()
            root = Path(str(cfg.get("project_dir") or ".")).expanduser()
            root.mkdir(parents=True, exist_ok=True)
            # truyen dang go trong o se bi bo qua khi chay ban mau -> luu lai truoc
            backup = ""
            story = (cfg.get("story") or "").strip()
            if story:
                ts = time.strftime("%Y%m%d-%H%M%S")
                f = root / f"_truyen_da_luu_{ts}.txt"
                f.write_text(cfg["story"], encoding="utf-8")
                backup = str(f)
            mdir = root / "_ban_mau"
            cfg.update({"project_dir": str(mdir), "story": "", "story_title": "",
                        "group_by_story": False, "draft_name": "Ban mau",
                        "parts": {**(cfg.get("parts") or {}), "enabled": False}})
            save_config(cfg)
            log("=== BAN MAU: chuyen sang che do du lieu mau (3 canh / 10.5s) ===")
            if backup:
                log(f"[mau] Van ban truyen dang nhap da duoc luu vao: {backup}")
            rc = run_cmd([sys.executable, str(HERE / "make_sample.py"), "--out", str(mdir)], HERE, "mau")
            self._json({"ok": rc == 0, "rc": rc, "dir": str(mdir), "backup": backup})
        elif self.path == "/api/prompt":
            cfg = load_config()
            try:
                p = build_prompt(cfg)
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            log("=== GEMINI WEB: da tao prompt tom tat (%d ky tu) ===" % len(p))
            self._json({"ok": True, "prompt": p, "chars": len(p)})
        elif self.path == "/api/paste":
            body = self._body()
            cfg = load_config()
            for k in ("story", "story_title", "group_by_story", "project_dir"):
                if k in body:
                    cfg[k] = body[k]
            save_config(cfg)
            text = str(body.get("text") or "")
            book = parse_book(text)
            if not book:
                self._json({"ok": False, "msg": "Khong tim thay JSON kich ban trong van ban dan vao. "
                                                "Thu copy lai phan bat dau bang [ hoac { \"parts\" ..."}, 400)
                return
            try:
                res = apply_book(cfg, resolve_project_dir(cfg), book, "gemini-web")
                cfg["script_source"] = "gemini-web"
                save_config(cfg)
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 400)
                return
            self._json({"ok": True, **res})
        elif self.path == "/api/resplit":
            with LOCK:
                busy = STATE["state"] in ("running", "stopping")
            if busy:
                self._json({"ok": False, "msg": "Dang chay mot tien trinh khac."}, 409)
                return
            cfg = load_config()
            pdir = resolve_project_dir(cfg)
            parts = cfg.get("parts") or {}
            cmd = [sys.executable, str(HERE / "resplit.py"), "--project-dir", str(pdir),
                   "--seconds", str(parts.get("seconds") or 60),
                   "--count", str(int(parts.get("count") or 0)),
                   "--cps", str(parts.get("cps") or 14),
                   "--width", str(cfg.get("width", 1080)), "--height", str(cfg.get("height", 1920)),
                   "--fps", str(cfg.get("fps", 30)),
                   "--zoom-start", str(cfg.get("zoom_start", 1.0)),
                   "--zoom-end", str(cfg.get("zoom_end", 1.10))]
            if (cfg.get("draft_name") or "").strip():
                cmd += ["--draft-name", cfg["draft_name"].strip()]
            if cfg.get("output_dir"):
                cmd += ["--output-dir", str(cfg["output_dir"])]
            STATE["logs"] = []
            rc = run_cmd(cmd, HERE, "chia lai")
            meta = []
            mf = pdir / "parts.json"
            if mf.exists():
                meta = json.loads(mf.read_text(encoding="utf-8")).get("parts", [])
            self._json({"ok": rc == 0, "rc": rc, "dir": str(pdir),
                        "parts": [{"dir": p["dir"], "scenes": p["scenes"], "actual_s": p.get("actual_s")} for p in meta]})
        elif self.path == "/api/resolve":
            body = self._body()
            cfg = load_config()
            for k in ("project_dir", "story", "story_title", "group_by_story"):
                if k in body:
                    cfg[k] = body[k]
            try:
                d = resolve_project_dir(cfg)
                self._json({"ok": True, "dir": str(d)})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
        elif self.path == "/api/preview":
            cfg = load_config()
            pdir = resolve_project_dir(cfg)
            dirs = list_part_dirs(pdir) if parts_enabled(cfg) else []
            targets = dirs or ([pdir] if (pdir / "scenes.json").exists() else [])
            if not targets:
                self._json({"ok": False, "msg": "Chua co scenes.json trong du an."}, 400)
                return
            if STATE["state"] in ("running", "stopping"):
                self._json({"ok": False, "msg": "Dang chay tien trinh khac."}, 409)
                return
            outs = []
            for d in targets:
                cmd = [
                    sys.executable, str(HERE / "preview_video.py"),
                    "--project-dir", str(d),
                    "--width", str(int(cfg.get("width") or 1080)),
                    "--height", str(int(cfg.get("height") or 1920)),
                    "--fps", str(int(cfg.get("fps") or 30)),
                    "--zoom-start", str(cfg.get("zoom_start") or 1.0),
                    "--zoom-end", str(cfg.get("zoom_end") or 1.10),
                    "--fit", str(cfg.get("fit") or "crop"),
                ]
                rc = run_cmd(cmd, HERE, "preview")
                out = d / "preview.mp4"
                outs.append({"path": str(out), "exists": out.exists(), "rc": rc, "part": d.name})
            ok = all(o["rc"] == 0 for o in outs)
            self._json({"ok": ok, "count": len(outs), "items": outs,
                        "path": outs[0]["path"] if len(outs) == 1 else "",
                        "exists": outs[0]["exists"] if len(outs) == 1 else True})
        elif self.path == "/api/fill":
            cfg = load_config()
            pdir = resolve_project_dir(cfg)
            dirs = list_part_dirs(pdir) if parts_enabled(cfg) else []
            targets = dirs or ([pdir] if (pdir / "scenes.json").exists() else [])
            if not targets:
                self._json({"ok": False, "msg": "Chua co scenes.json trong du an."}, 400)
                return
            try:
                na = ni = 0
                for d in targets:
                    a, b = fill_missing_media(d, int(cfg.get("width") or 1080), int(cfg.get("height") or 1920))
                    na += a
                    ni += b
                log(f"[tam] Tao media tam: {na} audio im lang, {ni} anh mau -> {pdir} ({len(targets)} phan)")
                self._json({"ok": True, "audio": na, "images": ni, "parts": len(targets)})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
        else:
            self._json({"error": "not found"}, 404)


# ----------------------------------------------------------------------------- page
PAGE = r"""<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Story Video Tool</title>
<style>
  :root{
    --bg:#0f1216; --panel:#171c22; --panel2:#1e252d; --line:#2a323c;
    --txt:#e6edf3; --dim:#8b96a3; --accent:#3b82f6; --ok:#22c55e; --warn:#eab308; --err:#ef4444;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.5 "Segoe UI",system-ui,sans-serif}
  header{display:flex;align-items:center;gap:14px;padding:14px 20px;border-bottom:1px solid var(--line);background:var(--panel)}
  header h1{font-size:16px;margin:0;font-weight:600}
  .pill{font-size:12px;padding:3px 10px;border-radius:99px;background:var(--panel2);border:1px solid var(--line);color:var(--dim)}
  .pill.running{color:#93c5fd;border-color:#1d4ed8}
  .pill.done{color:#86efac;border-color:#15803d}
  .pill.error{color:#fca5a5;border-color:#b91c1c}
  .pill.stopping{color:#fde68a;border-color:#a16207}
  .pill.stopped{color:#fde68a;border-color:#a16207}
  main{display:grid;grid-template-columns:minmax(360px,520px) 1fr;gap:16px;padding:16px 20px;max-width:1400px;margin:0 auto}
  @media (max-width:980px){main{grid-template-columns:1fr}}
  .card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px}
  .card h2{font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:var(--dim);margin:0 0 10px}
  label{display:block;font-size:12px;color:var(--dim);margin:10px 0 4px}
  input[type=text],input[type=password],input[type=number],textarea,select{
    width:100%;background:var(--panel2);border:1px solid var(--line);border-radius:8px;
    color:var(--txt);padding:8px 10px;font:inherit;outline:none}
  input:focus,textarea:focus{border-color:var(--accent)}
  textarea{min-height:110px;resize:vertical}
  .row{display:flex;gap:10px}
  .row>*{flex:1}
  .btns{display:flex;gap:10px;margin-top:14px}
  button{border:0;border-radius:10px;padding:12px 18px;font:inherit;font-weight:600;cursor:pointer;color:#fff}
  button:disabled{opacity:.4;cursor:not-allowed}
  #btnStart{background:var(--ok);flex:2}
  #btnStop{background:var(--err);flex:1}
  #btnSample{background:#374151;padding:8px 12px;font-weight:500;font-size:12px}
  #btnFill{background:#374151;padding:8px 12px;font-weight:500;font-size:12px}
  #btnPreview{background:#7c3aed;padding:8px 12px;font-weight:500;font-size:12px}
  .hint{font-size:12px;color:var(--dim);margin-top:4px}
  .okline{color:#86efac}
  .mini{background:#334155;padding:7px 10px;font-size:12px;font-weight:500;border-radius:8px;margin:8px 6px 0 0}
  .presets{display:flex;flex-wrap:wrap}
  details{border:1px solid var(--line);border-radius:10px;margin-top:14px;background:var(--panel2)}
  details summary{cursor:pointer;padding:10px 12px;font-weight:600;font-size:13px;color:#cbd5e1}
  details .inner{padding:2px 12px 14px}
  .switch{display:flex;align-items:center;gap:8px;margin:8px 0 0;font-size:13px;color:var(--txt)}
  .switch input{width:auto}
  ol.stages{list-style:none;padding:0;margin:0}
  ol.stages li{display:flex;align-items:center;gap:10px;padding:8px 4px;border-bottom:1px dashed var(--line)}
  ol.stages li:last-child{border-bottom:0}
  .ic{width:20px;text-align:center;font-weight:700}
  .st-pending{color:#4b5563}.st-running{color:#60a5fa}.st-done{color:var(--ok)}
  .st-skipped{color:var(--warn)}.st-error{color:var(--err)}
  .st-note{font-size:12px;color:var(--dim)}
  #log{background:#0b0e12;border:1px solid var(--line);border-radius:10px;padding:10px;
       height:420px;overflow:auto;font:12px/1.45 Consolas,monospace;white-space:pre-wrap;color:#c9d4e0}
  .logline-err{color:#fca5a5}
  #result{margin-top:10px;font-size:12px;color:var(--dim);display:none}
  #result code{color:#93c5fd;word-break:break-all}
</style>
</head>
<body>
<header>
  <h1>🎬 Story Video Tool</h1>
  <span id="pill" class="pill">chua chay</span>
  <span style="flex:1"></span>
  <span class="hint" id="saveState"></span>
  <span class="hint" id="projHint"></span>
</header>
<main>
  <section class="card">
    <h2>Dự án</h2>
    <label>Thư mục dự án (thư mục CHA chứa các truyện)</label>
    <input type="text" id="project_dir" placeholder="D:\\video\\du-an-cua-toi">
    <div class="switch"><input type="checkbox" id="group_by_story" checked><span>Mỗi văn bản truyện = 1 thư mục riêng (chứa part_01, part_02… bên trong)</span></div>
    <div class="hint">Mỗi truyện được tách thư mục riêng, tên lấy từ đoạn đầu truyện + mã hash, ví dụ
      <code>&lt;Thu muc du an&gt;\dem-ay-ngoai-bien_3f2a91c7\part_01\</code>. Dán lại đúng văn bản đó thì tool dùng lại đúng thư mục cũ;
      truyện khác thì thư mục khác, không ghi đè nhau. Bỏ tick nếu muốn tất cả nằm chung 1 thư mục.
      <br><span id="projResolved"></span></div>
    <label>Tên truyện (dùng để đặt tên thư mục)</label>
    <input type="text" id="story_title" placeholder="VD: Bach Dang 1288">
    <div class="hint">Đây là tên <b>thư mục</b> chứa truyện này (bỏ dấu, thay khoảng trắng bằng <code>-</code>). Để trống thì tool tự lấy
      đoạn đầu văn bản truyện làm tên. Nếu bạn dùng lại đúng tên này cho một truyện khác, tool tự thêm đuôi mã hash để không ghi đè truyện cũ.</div>
    <label>Văn bản truyện (dùng khi bật AI viết kịch bản)</label>
    <textarea id="story" placeholder="Dán văn bản truyện vào đây..."></textarea>
    <div class="hint"><b>Khi ô này có chữ, tool luôn chia kịch bản lại từ văn bản này</b> — bỏ qua scenes.json/part cũ
      trong thư mục. Muốn dùng lại dữ liệu có sẵn (hoặc bản mẫu) thì xoá trống ô này. Nút "Tạo dự án mẫu" sẽ tự
      chuyển sang thư mục <code>_ban_mau</code> và lưu văn bản đang nhập ra file trước khi làm trống ô.</div>
    <div class="switch"><input type="checkbox" id="auto_split" checked><span>Nếu không bật AI: tự chia cảnh theo câu (chất lượng kém hơn)</span></div>
    <label>Tên video (không bắt buộc)</label>
    <input type="text" id="draft_name" placeholder="mặc định = tên thư mục dự án">
    <div class="switch"><input type="checkbox" id="parts_enabled"><span>Chia truyện thành nhiều PHẦN — mỗi phần là 1 video riêng</span></div>
    <div class="row">
      <div><label>Số phần (0 = AI tự chia)</label><input type="number" id="parts_count" value="0"></div>
      <div><label>Thời lượng mỗi phần (giây)</label><input type="number" id="parts_seconds" value="60"></div>
      <div><label>Tốc độ đọc (ký tự/giây)</label><input type="number" id="parts_cps" step="0.5" value="14"></div>
    </div>
    <div class="hint">AI chia kịch bản thành các phần, mỗi phần dài cỡ thời lượng bạn nhập (~<b>số giây × tốc độ đọc</b> ký tự),
      kết thúc ở tình tiết gây tò mò để người xem đón phần sau. Mỗi phần có thư mục <code>part_01</code>, <code>part_02</code>…
      với draft CapCut + MP4 riêng. Sau khi tạo giọng đọc, tool <b>đo lại thời lượng thật</b> và chuyển cảnh cuối sang phần sau
      nếu phần đó dài quá 120% mục tiêu. Tốc độ đọc thực tế: tiếng Việt ~13–15, tiếng Anh ~15–17 ký tự/giây.<br>
      <b>Lưu ý:</b> nhập <b>Số phần ≥ 1</b> là tự bật chế độ này, không cần tick ô. Nếu tổng nội dung ngắn hơn
      (số phần × thời lượng) thì tool ưu tiên <b>thời lượng</b> — sẽ ra ít phần hơn hoặc phần ngắn hơn, và ghi cảnh báo vào log.</div>
    <label>Ghi draft vào (chế độ test — bỏ trống = thư mục Projects của CapCut)</label>
    <input type="text" id="output_dir" placeholder="bỏ trống để ghi thật vào CapCut">
    <label>Khung hình video (định dạng đăng mạng xã hội)</label>
    <div class="row">
      <div><select id="ratio">
        <option value="9:16">9:16 dọc — 1080×1920 (TikTok, Reels, Shorts)</option>
        <option value="16:9">16:9 ngang — 1920×1080 (YouTube, Facebook)</option>
        <option value="4:5">4:5 — 1080×1350 (Instagram feed)</option>
        <option value="1:1">1:1 vuông — 1080×1080 (feed, carousel)</option>
        <option value="3:4">3:4 — 1080×1440 (ảnh dọc / tablet)</option>
      </select></div>
      <div><select id="fit">
        <option value="crop">Lấp đầy khung (cắt bớt mép ảnh)</option>
        <option value="pad">Giữ nguyên ảnh (thêm viền đen)</option>
      </select></div>
    </div>
    <div class="hint">Nếu ảnh AI vẽ khác tỉ lệ khung đã chọn: <b>lấp đầy</b> = đẹp, mất phần thừa;
      <b>giữ nguyên</b> = thấy đủ ảnh nhưng có viền đen. Vẽ ảnh đúng tỉ lệ (workflow ComfyUI) là tốt nhất.
      Áp dụng cho cả draft CapCut và MP4 xem trước. FPS cố định 30.</div>
    <div class="row">
      <div><label>Zoom đầu</label><input type="number" id="zoom_start" step="0.01" value="1.0"></div>
      <div><label>Zoom cuối</label><input type="number" id="zoom_end" step="0.01" value="1.10"></div>
    </div>
    <div class="switch"><input type="checkbox" id="replace" checked><span>Ghi đè draft nếu đã tồn tại</span></div>

    <details>
      <summary>Soạn kịch bản bằng AI (LLM)</summary>
      <div class="inner">
        <div class="switch"><input type="checkbox" id="llm_enabled"><span>Bật</span></div>
        <div class="presets">
          <button class="mini" data-preset="gemini">Gemini (tóm tắt tốt, cần key)</button>
          <button class="mini" data-preset="ollama">Ollama local (không cần key)</button>
          <button class="mini" data-preset="deepseek">DeepSeek</button>
          <button class="mini" data-preset="openai">OpenAI</button>
        </div>
        <div class="hint" id="llmDetect"></div>
        <div class="hint">Bước <b>tóm tắt + viết lại kịch bản</b> chỉ chạy khi bật AI ở đây. Không bật = chỉ cắt câu theo dấu chấm (không tóm tắt, prompt ảnh là tiếng Việt).<br>
        AI <b>tự nhận biết ngôn ngữ</b>: truyện tiếng Anh → kịch bản tiếng Anh, tiếng Việt → tiếng Việt, tiếng Trung → tiếng Trung... Riêng prompt vẽ tranh luôn là tiếng Anh.</div>
        <div class="hint">Model chạy trên máy (Ollama, LM Studio): <b>để trống API key</b>. Dịch vụ ngoài (Gemini/DeepSeek/OpenAI): dán key.
        Gemini dùng chung một key với <code>subtitle-rewriter</code>, lấy ở <a href="https://aistudio.google.com/apikey" target="_blank">aistudio.google.com/apikey</a>.</div>
        <div class="hint"><b>Không có key?</b> Dùng nút <b>📋 Copy prompt cho Gemini web</b> bên dưới: tool sinh sẵn prompt tóm tắt + mở
        <code>gemini.google.com</code>, bạn dán vào đó rồi dán kết quả JSON trở lại — chất lượng tóm tắt y như dùng API, không cần key.</div>
        <label>API Base URL</label><input type="text" id="llm_base_url" placeholder="https://api.deepseek.com/v1">
        <label>API Key</label><input type="password" id="llm_api_key">
        <label>Model</label><input type="text" id="llm_model" placeholder="deepseek-chat">
        <label>Số cảnh mong muốn (0 = AI tự chia)</label><input type="number" id="llm_scene_count" value="0">
        <hr style="border-color:#2a2f3a;margin:14px 0">
        <div class="hint"><b>Cách 2 — dùng Gemini web miễn phí (không cần API key, không cần bật AI ở trên)</b></div>
        <button class="mini" id="btnPrompt">📋 Copy prompt tóm tắt + mở Gemini</button>
        <label style="margin-top:10px">Dán kết quả JSON của Gemini vào đây</label>
        <textarea id="pasteJson" style="min-height:110px" placeholder='[{"text":"...","prompt":"..."}]  hoặc  {"parts":[{"title":"...","scenes":[...]}]}'></textarea>
        <button class="mini" id="btnPaste">💾 Lưu kịch bản đã dán</button>
        <label style="margin-top:14px">Prompt của bạn (được chèn vào đầu yêu cầu, ưu tiên cao nhất)</label>
        <input type="text" id="prompt_extra" placeholder="VD: giữ nguyên lời thoại nhân vật; chia đúng 5 phần; kết mỗi phần bằng câu hỏi">
        <div class="hint">Dòng này áp dụng cho <b>cả 2 cách</b>: prompt copy sang Gemini web <b>và</b> lời gọi API ở trên.
        Để trống = chỉ dùng quy tắc mặc định của tool.</div>
      </div>
    </details>

    <details>
      <summary>Tạo giọng đọc (GPT-SoVITS)</summary>
      <div class="inner">
        <div class="switch"><input type="checkbox" id="tts_enabled"><span>Bật</span></div>
        <div class="hint" id="ttsDetect"></div>
        <label>API Base URL</label><input type="text" id="tts_base_url" placeholder="http://127.0.0.1:9880">
        <label>File mẫu giọng (.wav, ~10 giây)</label><input type="text" id="tts_ref_audio" placeholder="D:\\giong\\mau-10s.wav">
        <label>Câu nói trong file mẫu</label><input type="text" id="tts_prompt_text">
        <div class="row">
          <div><label>Ngôn ngữ text</label><select id="tts_text_lang"><option value="auto">auto (theo ngôn ngữ truyện)</option><option value="vi">vi</option><option value="en">en</option><option value="zh">zh</option><option value="ja">ja</option><option value="ko">ko</option></select></div>
          <div><label>Ngôn ngữ mẫu</label><select id="tts_prompt_lang"><option>vi</option><option>zh</option><option>en</option><option>ja</option><option>ko</option></select></div>
        </div>
      </div>
    </details>

    <details>
      <summary>Vẽ tranh (ComfyUI / SDXL)</summary>
      <div class="inner">
        <div class="switch"><input type="checkbox" id="image_enabled"><span>Bật</span></div>
        <div class="hint" id="imgDetect"></div>
        <label>API Base URL</label><input type="text" id="image_base_url" placeholder="http://127.0.0.1:8188">
        <label>File workflow (API format)</label><input type="text" id="image_workflow_file" placeholder="D:\\comfy\\workflow_api.json">
        <div class="hint">Workflow phải có placeholder <code>{{PROMPT}}</code>, <code>{{SEED}}</code>, <code>{{PREFIX}}</code> trong các ô tương ứng.</div>
        <label>Seed gốc (0 = giữ nguyên trong workflow)</label><input type="number" id="image_seed" value="0">
      </div>
    </details>

    <div class="btns">
      <button id="btnStart">▶ Bắt đầu</button>
      <button id="btnStop" disabled>■ Dừng</button>
    </div>
    <div style="margin-top:10px"><button id="btnSample">Tạo dự án mẫu</button> <button id="btnFill">Tạo media tạm (thử nhanh)</button> <button id="btnPreview">🎬 Render MP4 xem trước</button> <button id="btnResplit">🔀 Chia lại phần theo thời lượng</button></div>
    <div class="hint">"Tạo media tạm": sinh audio im lặng + ảnh màu cho mọi cảnh còn thiếu, để xem được video hoàn chỉnh khi chưa có voice/ảnh thật. "Render MP4": xuất preview.mp4 bằng ffmpeg (có zoom) — xem được trên máy này dù không có CapCut.</div>
  </section>

  <section class="card">
    <h2>Tiến trình</h2>
    <ol class="stages" id="stages"></ol>
    <div id="result"></div>
    <h2 style="margin-top:16px">Nhật ký</h2>
    <div id="log"></div>
  </section>
</main>
<script>
const IDS = ["project_dir","story","draft_name","output_dir","width","height","fps","zoom_start","zoom_end","replace"];
const CLIENT_BUILD = "__BUILD__";
let staleWarned = false;
const LLM = {enabled:"llm_enabled", base_url:"llm_base_url", api_key:"llm_api_key", model:"llm_model", scene_count:"llm_scene_count"};
const TTS = {enabled:"tts_enabled", base_url:"tts_base_url", ref_audio:"tts_ref_audio", prompt_text:"tts_prompt_text", text_lang:"tts_text_lang", prompt_lang:"tts_prompt_lang"};
const IMG = {enabled:"image_enabled", base_url:"image_base_url", workflow_file:"image_workflow_file", seed:"image_seed"};
const LABELS = {script:"Soạn kịch bản (LLM)", tts:"Tạo giọng đọc (GPT-SoVITS)", images:"Vẽ tranh (ComfyUI)", draft:"Đóng gói draft CapCut"};
const ICONS = {pending:["○","st-pending"], running:["◐","st-running"], done:["✔","st-done"], skipped:["↷","st-skipped"], error:["✖","st-error"]};
const $ = id => document.getElementById(id);
let lastLogLen = 0;

const RATIOS = {
  "9:16": [1080, 1920],
  "16:9": [1920, 1080],
  "4:5":  [1080, 1350],
  "1:1":  [1080, 1080],
  "3:4":  [1080, 1440],
};

function fillForm(cfg){
  $("project_dir").value = cfg.project_dir || "";
  $("story").value = cfg.story || "";
  $("story_title").value = cfg.story_title || "";
  $("prompt_extra").value = cfg.prompt_extra || "";
  $("auto_split").checked = cfg.auto_split !== false;
  $("group_by_story").checked = cfg.group_by_story !== false;
  $("draft_name").value = cfg.draft_name || "";
  const P = cfg.parts || {};
  $("parts_enabled").checked = !!P.enabled;
  $("parts_count").value = P.count ?? 0;
  $("parts_seconds").value = P.seconds ?? 60;
  $("parts_cps").value = P.cps ?? 14;
  $("output_dir").value = cfg.output_dir || "";
  const w = +cfg.width || 1080, h = +cfg.height || 1920;
  let ratio = cfg.ratio || "";
  if (!RATIOS[ratio]){
    ratio = "9:16";
    for (const [k, v] of Object.entries(RATIOS)){ if (v[0] === w && v[1] === h){ ratio = k; break; } }
  }
  $("ratio").value = ratio;
  $("fit").value = cfg.fit === "pad" ? "pad" : "crop";
  $("zoom_start").value = cfg.zoom_start; $("zoom_end").value = cfg.zoom_end;
  $("replace").checked = !!cfg.replace;
  for (const [k,id] of Object.entries(LLM)){
    if (k === "enabled") $(id).checked = !!cfg.llm.enabled;
    else $(id).value = cfg.llm[k] ?? "";
  }
  $("tts_enabled").checked = !!cfg.tts.enabled;
  $("tts_base_url").value = cfg.tts.base_url || "";
  $("tts_ref_audio").value = cfg.tts.ref_audio || "";
  $("tts_prompt_text").value = cfg.tts.prompt_text || "";
  $("tts_text_lang").value = cfg.tts.text_lang || "auto";
  $("tts_prompt_lang").value = cfg.tts.prompt_lang || "vi";
  $("image_enabled").checked = !!cfg.image.enabled;
  $("image_base_url").value = cfg.image.base_url || "";
  $("image_workflow_file").value = cfg.image.workflow_file || "";
  $("image_seed").value = cfg.image.seed || 0;
  $("projHint").textContent = cfg.project_dir || "";
  resolveHint();
}

let resolveTimer = null;
async function resolveHint(){
  const el = $("projResolved");
  if (!el) return;
  const story = $("story").value.trim(), title = $("story_title").value.trim();
  if (!$("group_by_story").checked || (!story && !title)){
    el.textContent = "→ Truyện sẽ nằm ngay trong: " + ($("project_dir").value.trim() || "(chưa nhập)");
    return;
  }
  el.textContent = "→ Thư mục của truyện này: đang tính…";
  try{
    const r = await fetch("/api/resolve", {method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({project_dir:$("project_dir").value.trim(), story:$("story").value,
                           story_title:title, group_by_story:true})});
    const j = await r.json();
    el.textContent = j.ok ? ("→ Thư mục của truyện này: " + j.dir) : ("→ " + (j.msg || "không tính được"));
  }catch(e){ el.textContent = ""; }
}

function scheduleResolve(){ clearTimeout(resolveTimer); resolveTimer = setTimeout(resolveHint, 600); }

function collect(){
  const cfg = {};
  cfg.project_dir = $("project_dir").value.trim();
  cfg.story = $("story").value;
  cfg.story_title = $("story_title").value.trim();
  cfg.auto_split = $("auto_split").checked;
  cfg.group_by_story = $("group_by_story").checked;
  cfg.draft_name = $("draft_name").value.trim();
  const pCount = +$("parts_count").value || 0;
  cfg.parts = {enabled:$("parts_enabled").checked || pCount > 0, count:pCount,
               seconds:+$("parts_seconds").value || 60, cps:+$("parts_cps").value || 14};
  cfg.output_dir = $("output_dir").value.trim();
  const r = RATIOS[$("ratio").value] || RATIOS["9:16"];
  cfg.ratio = $("ratio").value;
  cfg.fit = $("fit").value;
  cfg.width = r[0];
  cfg.height = r[1];
  cfg.fps = 30;
  cfg.zoom_start = +$("zoom_start").value;
  cfg.zoom_end = +$("zoom_end").value;
  cfg.replace = $("replace").checked;
  cfg.llm = {enabled:$("llm_enabled").checked, base_url:$("llm_base_url").value.trim(), api_key:$("llm_api_key").value,
             model:$("llm_model").value.trim(), scene_count:+$("llm_scene_count").value || 0};
  cfg.prompt_extra = $("prompt_extra").value.trim();
  cfg.tts = {enabled:$("tts_enabled").checked, base_url:$("tts_base_url").value.trim(), ref_audio:$("tts_ref_audio").value.trim(),
             prompt_text:$("tts_prompt_text").value, text_lang:$("tts_text_lang").value, prompt_lang:$("tts_prompt_lang").value};
  cfg.image = {enabled:$("image_enabled").checked, base_url:$("image_base_url").value.trim(),
               workflow_file:$("image_workflow_file").value.trim(), seed:+$("image_seed").value || 0};
  return cfg;
}

async function loadCfg(){
  const r = await fetch("/api/config"); fillForm(await r.json());
}

async function start(){
  const r = await fetch("/api/start", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(collect())});
  const j = await r.json();
  if(!j.ok) alert(j.msg || "Khong the bat dau");
  lastLogLen = 0; $("log").textContent = "";
}

async function stop(){ await fetch("/api/stop", {method:"POST"}); }

async function sample(){
  $("log").textContent = "Dang tao du an mau ...";
  const r = await fetch("/api/sample", {method:"POST"});
  const j = await r.json();
  if (j.ok){
    await loadCfg();   // form chuyen sang che do ban mau: o truyen duoc lam trong
    $("log").textContent = "Da tao du an mau tai: " + j.dir
      + (j.backup ? ("\nTruyen ban dang nhap da duoc luu lai o: " + j.backup) : "")
      + "\nBan mau co 3 canh / 10.5s -> bam 'Bat dau' de dong goi draft.";
  } else {
    $("log").textContent = "Tao mau that bai (ma " + j.rc + ")";
  }
}

function renderStages(stages){
  const ol = $("stages"); ol.innerHTML = "";
  for (const k of ["script","tts","images","draft"]){
    const s = stages[k] || {status:"pending", note:""};
    const li = document.createElement("li");
    const [ic, cls] = ICONS[s.status] || ICONS.pending;
    li.innerHTML = `<span class="ic ${cls}">${ic}</span><span>${LABELS[k]}</span>
      <span style="flex:1"></span><span class="st-note">${s.note || ""}</span>`;
    ol.appendChild(li);
  }
}

function pill(state){
  const p = $("pill");
  p.className = "pill " + state;
  p.textContent = ({idle:"chua chay", running:"DANG CHAY", stopping:"DANG DUNG", stopped:"DA DUNG", done:"HOAN TAT", error:"CO LOI"})[state] || state;
}

async function poll(){
  try{
    const r = await fetch("/api/status");
    const s = await r.json();
    if (s.build && s.build !== CLIENT_BUILD && !staleWarned){
      staleWarned = true;
      $("saveState").innerHTML = '<span style="color:#fca5a5">⚠️ Trang đang là bản CŨ — nhấn Ctrl+F5 để cập nhật</span>';
    }
    pill(s.state);
    renderStages(s.stages);
    const busy = (s.state === "running" || s.state === "stopping");
    $("btnStart").disabled = busy;
    $("btnStop").disabled = !busy;
    if (s.logs.length !== lastLogLen){
      const box = $("log");
      const frag = document.createDocumentFragment();
      for (let i = lastLogLen; i < s.logs.length; i++){
        const d = document.createElement("div");
        d.textContent = s.logs[i];
        if (s.logs[i].includes("[LOI]")) d.className = "logline-err";
        frag.appendChild(d);
      }
      box.appendChild(frag);
      box.scrollTop = box.scrollHeight;
      lastLogLen = s.logs.length;
    }
    const res = $("result");
    if (s.result){
      res.style.display = "block";
      if (Array.isArray(s.result.parts) && s.result.parts.length){
        let h = `✔ ${s.result.parts.length} phần (mỗi phần 1 draft riêng)<br>`;
        for (const p of s.result.parts){
          h += `&nbsp;&nbsp;• <b>${p.title || p.project_dir}</b> — draft <code>${p.draft_name}</code><br>`;
        }
        h += `Phụ đề: <code>${s.result.parts[0].srt || "(khong co)"}</code> … mỗi phần 1 file subtitles.srt`;
        if (Array.isArray(s.result.rst) && s.result.rst.length){
          h += `<br>Kịch bản đọc kèm thời gian: <code>${s.result.rst.join("</code>, <code>")}</code>`;
        }
        res.innerHTML = h;
      } else {
        res.innerHTML = `✔ Draft: <code>${s.result.output_dir}</code><br>Phụ đề: <code>${s.result.srt || "(khong co)"}</code>`
          + (Array.isArray(s.result.rst) && s.result.rst.length
              ? `<br>Kịch bản đọc kèm thời gian: <code>${s.result.rst.join("</code>, <code>")}</code>` : "");
      }
    } else res.style.display = "none";
  }catch(e){}
}

const PRESETS = {
  gemini:   {base_url:"https://generativelanguage.googleapis.com/v1beta/openai", model:"gemini-2.5-flash"},
  ollama:   {base_url:"http://127.0.0.1:11434/v1", model:"llama3.1", key:""},
  deepseek: {base_url:"https://api.deepseek.com/v1", model:"deepseek-chat"},
  openai:   {base_url:"https://api.openai.com/v1", model:"gpt-4o-mini"}
};

async function genPrompt(){
  const r = await fetch("/api/prompt", {method:"POST"});
  const j = await r.json();
  if (!j.ok){ $("log").textContent = j.msg || "Khong tao duoc prompt"; return; }
  let copied = false;
  try { await navigator.clipboard.writeText(j.prompt); copied = true; } catch(e){}
  $("pasteJson").value = "";
  $("log").textContent =
    (copied ? "Da copy prompt (" + j.chars + " ky tu) vao clipboard.\n" : "Khong copy duoc tu dong — prompt hien trong console.\n")
    + "1) Dan prompt vao Gemini (cua so vua mo)  2) Copy ket qua JSON  3) Dan vao o 'Dan ket qua JSON' roi bam 'Luu kich ban da dan'.";
  if (!copied) console.log(j.prompt);
  window.open("https://gemini.google.com/app", "_blank");
}

async function pasteBook(){
  const t = $("pasteJson").value.trim();
  if (!t){ $("log").textContent = "Chua dan JSON ket qua cua Gemini."; return; }
  const r = await fetch("/api/paste", {method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({text:t, story:$("story").value, story_title:$("story_title").value,
                          group_by_story:$("group_by_story").checked, project_dir:$("project_dir").value})});
  const j = await r.json();
  if (!j.ok){ $("log").textContent = "[LOI] " + (j.msg || "Khong luu duoc"); return; }
  $("log").textContent = "Da luu kich ban Gemini: " + (j.mode === "parts"
      ? (j.parts + " phan / " + j.scenes + " canh") : (j.scenes + " canh"))
      + " (" + j.lang + ") -> " + j.dir
      + "\nDa tao file doc kem thoi gian: kich_ban.rst (moi phan 1 file + 1 file tong)."
      + "\nGio bam 'Tao media tam' (neu chua co audio/anh) roi 'Bat dau'.";
  await loadCfg();
}

document.querySelectorAll("[data-preset]").forEach(b => {
  b.onclick = () => {
    const p = PRESETS[b.dataset.preset]; if (!p) return;
    $("llm_base_url").value = p.base_url;
    $("llm_model").value = p.model;
    if (p.key !== undefined) $("llm_api_key").value = p.key;
    $("llm_enabled").checked = true;
    saveNow();
  };
});

let saveTimer = null;
function saveNow(){
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    try{
      await fetch("/api/config", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(collect())});
      $("saveState").textContent = "✔ Đã lưu cấu hình";
    }catch(e){}
  }, 400);
}
document.querySelectorAll("input,textarea,select").forEach(el => {
  el.addEventListener("change", saveNow);
  el.addEventListener("input", saveNow);
});
["story", "story_title", "project_dir", "group_by_story"].forEach(id => {
  const el = $(id);
  if (el){ el.addEventListener("input", scheduleResolve); el.addEventListener("change", scheduleResolve); }
});

async function detect(){
  try{
    const d = await (await fetch("/api/detect")).json();
    if (d.ollama){
      $("llmDetect").innerHTML = '<span class="okline">🟢 Phát hiện Ollama tại cổng 11434 — bấm preset "Ollama local" là xong, không cần API key.</span>';
    } else {
      const base = ($("llm_base_url").value || "").replace(/^https?:\/\//i, "");
      const localModel = /^(127\.|localhost|0\.0\.0\.0|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(base) && !$("llm_api_key").value;
      if (localModel && $("llm_enabled").checked){
        $("llm_enabled").checked = false;
        $("llmDetect").innerHTML = '<span style="color:#fca5a5">⚠️ Không thấy model AI local đang chạy — đã tắt "Soạn kịch bản bằng AI". Tool sẽ dùng chế độ tự chia cảnh. Muốn bật AI: cài Ollama (miễn phí) hoặc dùng key DeepSeek/OpenAI.</span>';
        saveNow();
      } else if (localModel){
        $("llmDetect").innerHTML = '<span style="color:#fde68a">⚠️ Chưa thấy model local — cần chạy Ollama (hoặc LM Studio) trước khi bật.</span>';
      }
    }
    if (d.gpt_sovits){
      $("ttsDetect").innerHTML = '<span class="okline">🟢 Phát hiện GPT-SoVITS tại cổng 9880 — đã tự bật, chỉ cần chọn file mẫu giọng 1 lần.</span>';
      if (!$("tts_enabled").checked){ $("tts_enabled").checked = true; saveNow(); }
    }
    if (d.comfyui){
      $("imgDetect").innerHTML = '<span class="okline">🟢 Phát hiện ComfyUI tại cổng 8188 — đã tự bật, chỉ cần trỏ file workflow 1 lần.</span>';
      if (!$("image_enabled").checked){ $("image_enabled").checked = true; saveNow(); }
    }
  }catch(e){}
}

$("btnPreview").onclick = async () => {
  $("btnPreview").disabled = true;
  $("result").innerHTML = '<div class="hint">Đang render MP4... (video càng dài càng lâu, xem log bên dưới)</div>';
  try{
    const r = await fetch("/api/preview", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({})});
    const j = await r.json();
    if (j.ok && j.items && j.items.length > 1){
      let h = '<div class="okline">✔ Đã render ' + j.items.length + ' MP4 (mỗi phần 1 video):</div>';
      for (const it of j.items){ h += '• ' + (it.part || "") + ': ' + it.path + '<br>'; }
      $("result").innerHTML = h;
    } else if (j.ok && j.exists){
      $("result").innerHTML = '<div class="okline">✔ Đã render: ' + (j.path || (j.items && j.items[0] && j.items[0].path)) + '</div>';
    } else {
      $("result").innerHTML = '<div style="color:#fca5a5">✖ ' + (j.msg || "render thất bại, xem log") + '</div>';
    }
  }catch(e){
    $("result").innerHTML = '<div style="color:#fca5a5">✖ Lỗi: ' + e + '</div>';
  }
  $("btnPreview").disabled = false;
};
$("btnStart").onclick = start;
$("btnStop").onclick = stop;
$("btnSample").onclick = sample;
$("btnResplit").onclick = async () => {
  $("btnResplit").disabled = true;
  $("result").innerHTML = '<div class="hint">Đang đo lại audio và chia lại các phần... (xem log bên dưới)</div>';
  try{
    const r = await fetch("/api/resplit", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({})});
    const j = await r.json();
    if (j.ok && j.parts && j.parts.length){
      let h = '<div class="okline">✔ Đã chia lại thành ' + j.parts.length + ' phần:</div>';
      for (const p of j.parts){ h += '• ' + p.dir + ': ' + p.scenes + ' cảnh — ' + p.actual_s + 's<br>'; }
      $("result").innerHTML = h;
    } else {
      $("result").innerHTML = '<div style="color:#fca5a5">✖ ' + (j.msg || "chia lại thất bại, xem log") + '</div>';
    }
  }catch(e){
    $("result").innerHTML = '<div style="color:#fca5a5">✖ Lỗi: ' + e + '</div>';
  }
  $("btnResplit").disabled = false;
};
$("btnPrompt").onclick = genPrompt;
$("btnPaste").onclick = pasteBook;
$("btnFill").onclick = async () => {
  const r = await fetch("/api/fill", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({})});
  const j = await r.json();
  if (j.ok){
    $("result").innerHTML = '<div class="okline">✔ Đã tạo media tạm: ' + j.audio + ' audio, ' + j.images + ' ảnh. Giờ bấm "▶ Bắt đầu".</div>';
  } else {
    $("result").innerHTML = '<div style="color:#fca5a5">✖ ' + (j.msg || "không tạo được media tạm") + '</div>';
  }
};
loadCfg().then(detect);
setInterval(poll, 800);
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description="Web UI cho Story Video Tool")
    ap.add_argument("--port", type=int, default=8686)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    url = f"http://{args.host}:{args.port}/"
    if not CONFIG_PATH.exists():
        save_config(load_config())
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Story Video Tool UI dang chay tai: {url}")
    print("Nhan Ctrl+C de tat.")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nDa tat.")


if __name__ == "__main__":
    main()
