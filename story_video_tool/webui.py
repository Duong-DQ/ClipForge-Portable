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
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, urlopen

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
BUILD = "2026-12-31 11:00"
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
    "zoom_end": 1.04,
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
        "provider": "gemini",          # gemini | comfyui | openai
        "base_url": "http://127.0.0.1:8188",
        "workflow_file": "",
        "seed": 0,
        "api_base": "https://generativelanguage.googleapis.com/v1beta",
        "api_key": "",
        "model": "imagen-3.0-generate-002",
        "concurrency": 1,
        "comfyui_dir": "",
        "auto_setup": True,
        "style": (
            "2D cartoon illustration, thick black ink outlines, hand-drawn comic style, "
            "flat muted dark teal and brown palette, warm golden yellow highlight on the key object, "
            "simple crosshatch shading, subtle paper grain, single character standing full body in the centre, "
            "simple background, vertical 9:16 composition, no text, no watermark"
        ),
    },
}

LOCK = threading.Lock()
STOP_EVENT = threading.Event()
STATE = {
    "state": "idle",  # idle | running | stopping | done | error
    "stages": {k: {"status": "pending", "note": "", "progress": 0} for k in STEP_NAMES},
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


def set_stage(name: str, status: str, note: str = "", progress=None) -> None:
    with LOCK:
        cur = STATE["stages"].get(name) or {}
        STATE["stages"][name] = {
            "status": status,
            "note": note,
            "progress": progress if progress is not None else cur.get("progress", 0),
        }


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
    "Bạn là biên tập viên kịch bản cho video kể chuyện lịch sử / văn học, dạng dọc 9:16 cho TikTok/Reels.\n"
    "Nhiệm vụ: TÓM TẮT và VIẾT LẠI văn bản gốc thành kịch bản kể chuyện, chia thành nhiều cảnh.\n"
    "NGÔN NGỮ: tự nhận biết ngôn ngữ của văn bản gốc và viết 'text' BẰNG CHÍNH NGÔN NGỮ ĐÓ\n"
    "(văn bản tiếng Anh -> text tiếng Anh; tiếng Việt -> text tiếng Việt; tiếng Trung -> text tiếng Trung...).\n"
    "Không dịch sang ngôn ngữ khác. Riêng 'prompt' LUÔN viết bằng TIẾNG ANH cho model SDXL.\n"
    "CHÍNH TẢ TIẾNG VIỆT: khi viết tiếng Việt phải CÓ DẤU ĐẦY ĐỦ (dấu thanh, dấu mũ, dấu móc, chữ đ) — "
    "TUYỆT ĐỐI KHÔNG viết không dấu, không viết tắt kiểu 'ko', 'dc', 'ng'; giữ đúng dấu của tên riêng, địa danh.\n"
    "DẤU CÂU CHO GIỌNG ĐỌC (rất quan trọng — mỗi khối phụ đề là một CÂU TRỌN VẸN để giọng AI lên giọng ở đầu câu và trầm ở cuối câu):\n"
    "- Mỗi câu trong 'text' phải là CÂU HOÀN CHỈNH, dài 15-35 chữ; KHÔNG viết câu cụt, KHÔNG ngắt câu giữa ý bằng dấu chấm.\n"
    "- Chỉ đặt dấu chấm (.) khi thật sự hết ý. Các vế trong cùng một câu ngăn bằng dấu phẩy (,) để lấy hơi ngắn.\n"
    "- Trước chi tiết tạo kịch tính / bất ngờ, đặt dấu ba chấm (...) — ví dụ: 'Hắn ta... với ánh nhìn đầy hằn học', "
    "'... nhưng chủ quán lại không chịu nghe'. Dấu ba chấm KHÔNG dùng để kết thúc câu.\n"
    "PHONG CÁCH KỂ CHUYỆN (theo kiểu video ngắn đang lan truyền mạnh):\n"
    "- Mỗi cảnh chỉ kể MỘT hành động / MỘT sự kiện rõ ràng; không nhồi nhiều ý.\n"
    "- Mỗi 'text' gồm 1-2 câu trọn vẹn (mỗi câu 15-35 chữ), đọc tự nhiên mất 4-8 giây. Câu gọn, động từ mạnh, "
    "từ đời thường để người xem nghe là hiểu ngay; tránh từ khó, tránh viết tắt.\n"
    "- Mở đầu (cảnh 1) là câu hỏi HOOK gây sốc, nêu con số / chi tiết bất ngờ (ví dụ: 'Chỉ vì ăn cắp một ổ bánh mì "
    "phải ngồi tù 19 năm?'). Câu cuối là câu kết đọng, không cần thêm bài học.\n"
    "- Kể ở ngôi thứ 3, hiện tại; không bình luận dài dòng; không lặp ý giữa các cảnh.\n"
    "- Mỗi cảnh có 'headline': nhãn ngắn 3-7 chữ, kiểu câu hỏi hoặc cụm danh từ tóm tắt cảnh đó "
    "(ví dụ: 'Ngày được thả tự do', 'Lấy trộm bộ đồ bạc', 'Tấm giấy vàng của người tù khổ sai').\n"
    "Quy tắc:\n"
    "1. Giữ đúng sự kiện, tên nhân vật, địa danh, mốc thời gian của bản gốc; KHÔNG bịa thêm chi tiết.\n"
    "2. Rút gọn: bỏ các đoạn liệt kê, ngoại hình phụ, đoạn trùng ý; giữ lại diễn biến chính.\n"
    "3. Cảnh 1 phải là câu mở đầu gây tò mò (hook), cảnh cuối là câu kết đọng.\n"
    "4. Mỗi cảnh 1-2 câu trọn vẹn (4-8 giây đọc), mỗi câu 15-35 chữ, dùng dấu phẩy và dấu ba chấm đúng nhịp; "
    "tránh từ khó, tránh viết tắt.\n"
    "5. Mỗi cảnh có một 'prompt' TIẾNG ANH mô tả ĐÚNG NỘI DUNG hình ảnh của cảnh đó:\n"
    "   một nhân vật chính + hành động + vật quan trọng (key prop), bối cảnh đơn giản;\n"
    "   nếu cùng nhân vật qua nhiều cảnh thì mô tả ngoại hình giống nhau từng chữ để giữ nhất quán;\n"
    "   KHÔNG cần mô tả phong cách vẽ (tool tự nối style) và KHÔNG có chữ trong ảnh.\n"
    "   Ví dụ: 'an old fisherman with grey beard and conical hat, standing full body in the centre, "
    "holding a golden fish in both hands, simple wooden boat and calm sea behind'.\n"
    "6. Trả về DUY NHẤT một JSON array, không markdown, không giải thích trước/sau.\n"
    'Định dạng: [{"headline": "nhãn ngắn 3-7 chữ", "text": "lời kể tiếng Việt có dấu", "prompt": "english image prompt"}, ...]\n'
)

PARTS_FORMAT = (
    "7. Người dùng muốn CHIA THÀNH NHIỀU PHẦN (part) để đăng thành nhiều video riêng.\n"
    "{count_hint}"
    "   Mỗi part dài khoảng {seconds:.0f} giây đọc (ước tính ~{budget} ký tự cho phần 'text' của part đó,\n"
    "   tiếng Việt đọc ~{cps:.0f} ký tự/giây). Mục tiêu 90-110%: TUYỆT ĐỐI không vượt quá {max_chars} ký tự\n"
    "   (115%) và không ngắn hơn 90% mức này. PHẢI viết đủ khoảng {nsc} cảnh, mỗi cảnh 70-110 ký tự;\n"
    "   KHÔNG được tóm tắt ngắn hơn hay kết thúc sớm.\n"
    "   Mỗi part phải kết thúc ở một tình tiết gây tò mò (cliffhanger), và part sau nối tiếp part trước.\n"
    "   Đặt 'title' ngắn gọn, ví dụ: 'Phần 1: Người lạ trên bờ biển'.\n"
    "8. Trả về DUY NHẤT một JSON object, không markdown, không giải thích:\n"
    'Định dạng: {{"parts": [{{"title": "...", "scenes": [{{"headline": "nhãn ngắn 3-7 chữ", "text": "...", "prompt": "english image prompt"}}]}}]}}\n'
)


def script_system(parts_cfg: dict, story_chars: int = 0) -> str:
    """Prompt he thong: co chia part hay khong + ngan sach thoi luong."""
    parts_cfg = parts_cfg or {}
    seconds = float(parts_cfg.get("seconds") or 0)
    cps = float(parts_cfg.get("cps") or 14)
    if parts_cfg.get("enabled") and seconds <= 0:
        seconds = 60.0
    budget = int(seconds * cps)
    nsc = max(1, round(seconds / 6.0))
    head, tail = SCRIPT_SYSTEM.split("6. Trả về DUY NHẤT", 1)
    tail = "6. Trả về DUY NHẤT" + tail
    if parts_cfg.get("enabled"):
        n = int(parts_cfg.get("count") or 0)
        if n > 0:
            count_hint = f"   Chia thành đúng {n} part.\n"
        elif story_chars > 0:
            n_sug = max(1, min(30, round((story_chars / cps) / max(1.0, seconds))))
            count_hint = (f"   Truyện gốc ~{story_chars} ký tự (~{story_chars / cps:.0f} giây đọc) -> "
                          f"chia thành khoảng {n_sug} part, mỗi part ~{seconds:.0f} giây.\n")
        else:
            count_hint = "   Tự chọn số part phù hợp với độ dài truyện.\n"
        add = PARTS_FORMAT.format(count_hint=count_hint, seconds=seconds, budget=budget, cps=cps,
                                  max_chars=int(budget * 1.15), nsc=nsc)
        add = add.replace("7. Người dùng muốn CHIA THÀNH NHIỀU PHẦN",
                          f"7. Người dùng muốn CHIA THÀNH NHIỀU PHẦN (mỗi part ~{nsc} cảnh)")
        return head + add
    if seconds <= 0:
        return SCRIPT_SYSTEM
    dur = (
        f"7. TỔNG THỜI LƯỢNG MONG MUỐN: khoảng {seconds:.0f} giây đọc "
        f"(~{budget} ký tự cho phần 'text', ~{nsc} cảnh, mỗi cảnh 4-8 giây).\n"
        f"   PHẢI viết đủ khoảng {nsc} cảnh, mỗi cảnh 70-110 ký tự; KHÔNG được tóm tắt ngắn hơn hay kết thúc sớm.\n"
        "   Hãy kể đủ chi tiết diễn biến CÓ TRONG truyện gốc để tổng thời lượng đạt khoảng 90-110% mức này.\n"
        f"   TUYỆT ĐỐI không được vượt quá {int(budget * 1.15)} ký tự (~{seconds * 1.15:.0f} giây).\n"
        "   (không bịa sự kiện mới; có thể giữ thêm lời thoại, hành động, diễn biến phụ có trong truyện).\n"
        "   Nếu truyện gốc quá ngắn thì viết hết mức có thể.\n"
    )
    return head + dur + tail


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
        ]
        hl = str(sc.get("headline") or "").strip()
        if hl:
            out += ["HEADLINE:", "", "    " + hl.replace("\n", "\n    "), ""]
        out += [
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


def archive_stale_media(d: Path, new_scenes: list) -> bool:
    """Neu scenes.json cu khac noi dung moi -> chuyen images/audio cu vao _old_media_<ts> (khong xoa)."""
    sp = d / "scenes.json"
    if not sp.exists():
        return False
    try:
        old = json.loads(sp.read_text(encoding="utf-8"))
    except Exception:
        old = None
    old_t = [str(x.get("text", "")) for x in old] if isinstance(old, list) else []
    new_t = [str(x.get("text", "")) for x in new_scenes]
    if old_t == new_t:
        return False
    ts = time.strftime("%Y%m%d-%H%M%S")
    dest = d / f"_old_media_{ts}"
    moved = False
    for name in ("images", "audio"):
        src = d / name
        if src.is_dir() and any(src.iterdir()):
            dest.mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(src), str(dest / name))
                moved = True
            except Exception as ex:  # noqa: BLE001
                log(f"[kich ban] Khong chuyen duoc {name} cu: {ex}")
    if moved:
        log(f"[kich ban] Canh da thay doi -> anh/giong cu duoc luu vao {dest.name} (khong tron voi canh moi).")
    return moved


def write_book(pdir: Path, parts: list, lang: str, source: str = "llm-output") -> list:
    """Ghi cac part ra thu muc part_XX: scenes.json + lang.json + parts.json."""
    meta = []
    for i, p in enumerate(parts, 1):
        d = part_dir(pdir, i)
        d.mkdir(parents=True, exist_ok=True)
        scenes = p.get("scenes") or []
        archive_stale_media(d, scenes)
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


def fix_legacy_vietnamese(text: str) -> str:
    """Sua ky tu tu font/encoding cu: 'ƣ' (U+01A3) = 'ươ', 'Ƣ' = 'ƯƠ', 'ð'/'Ð' = 'đ'/'Đ'."""
    if not text or not isinstance(text, str):
        return text
    return (text.replace("ƣ", "ươ").replace("Ƣ", "ƯƠ")
                .replace("ð", "đ").replace("Ð", "Đ"))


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
                item = {
                    "text": fix_legacy_vietnamese(str(sc["text"]).strip()),
                    "prompt": str(sc.get("prompt", "")).strip(),
                }
                hl = fix_legacy_vietnamese(str(sc.get("headline", "")).strip())
                if hl:
                    item["headline"] = hl
                out.append(item)
        return out

    if isinstance(raw, dict):
        if not raw.get("parts") and str(raw.get("text", "")).strip():
            scenes = clean_scenes([raw])
            if scenes:
                return [{"title": "Phan 1", "scenes": scenes}]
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
    story = fix_legacy_vietnamese((cfg.get("story") or "").strip())
    if not story:
        raise RuntimeError("Chua nhap van ban truyen o o 'Van ban truyen'.")
    n = int((cfg.get("llm") or {}).get("scene_count") or 0)
    hint = f" So canh mong muon: {n}." if n > 0 else ""
    extra = (cfg.get("prompt_extra") or "").strip()
    extra_block = f"\n\nYEU CAU RIENG CUA NGUOI DUNG (uu tien cao nhat, phai tuan thu):\n{extra}" if extra else ""
    lang = detect_language(story)
    return (
        script_system(cfg.get("parts") or {}, len(story))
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
    archive_stale_media(pdir, clean)
    (pdir / "scenes.json").write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    write_lang(pdir, final_lang, source)
    write_script_rst(pdir, cfg)
    set_stage("script", "done", f"{len(clean)} canh ({final_lang}) -> scenes.json")
    log(f"[kich ban] OK ({source}): {len(clean)} canh ({final_lang}) -> {pdir / 'scenes.json'}")
    return {"mode": "single", "parts": 1, "scenes": len(clean), "lang": final_lang, "dir": str(pdir)}


class LLMError(RuntimeError):
    """Loi goi LLM; .code = HTTP code cuoi cung (None neu loi khac)."""

    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


def llm_chat(url: str, payload: dict, headers: dict, base_url: str, model: str):
    """Goi /chat/completions: tu thu lai khi 429/5xx, doi model Gemini khac neu qua tai, bo qua cau tra loi rong."""
    cands = [model]
    if "generativelanguage.googleapis.com" in (base_url or ""):
        cands += [m for m in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
                              "gemini-3.1-flash-lite-preview", "gemini-flash-lite-latest")
                  if m not in cands]
    waits = [2, 5, 10]
    last_code, last_detail = None, ""
    for mi, mdl in enumerate(cands):
        payload["model"] = mdl
        net_err = None
        for attempt in range(1, len(waits) + 2):
            try:
                resp = http_json(url, payload, headers, timeout=180)
                content = (((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
                if not content:
                    # model qua tai co the tra 200 nhung noi dung rong -> coi nhu loi tam thoi
                    last_code, last_detail = 500, "empty content"
                    if attempt <= len(waits):
                        wait = waits[attempt - 1]
                        log(f"[kich ban] {mdl} tra noi dung rong -> cho {wait}s roi thu lai (lan {attempt}/{len(waits)})...")
                        time.sleep(wait)
                        continue
                    break
                if mdl != model:
                    log(f"[kich ban] Model {model} khong dung duoc -> da chuyen sang {mdl}.")
                return resp, mdl
            except HTTPError as e:
                detail = ""
                try:
                    detail = e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    pass
                last_code, last_detail = e.code, detail
                if e.code in (429, 500, 502, 503, 504) and attempt <= len(waits):
                    wait = waits[attempt - 1]
                    log(f"[kich ban] {mdl} tra HTTP {e.code} (qua tai) -> cho {wait}s roi thu lai (lan {attempt}/{len(waits)})...")
                    time.sleep(wait)
                    continue
                break
            except URLError as e:
                net_err = e
                if attempt < 2:
                    time.sleep(2)
                    continue
                break
        if net_err is not None:
            raise net_err
        if last_code not in (404, 429, 500, 502, 503, 504):
            break  # loi cua key / request -> khong doi model
        if mi < len(cands) - 1:
            log(f"[kich ban] {mdl} tra HTTP {last_code} -> thu model khac ({cands[mi + 1]})...")
    hint = {
        401: "API key sai hoac het han",
        402: "Tai khoan het tien",
        429: "Bi gioi han so lan goi, thu lai sau it phut",
        404: "Sai Base URL (phai ket thuc bang /v1) hoac model khong ton tai",
        503: "Model dang qua tai (Google tam thoi het kha dung) — da tu thu lai va doi model khac, van loi thi thu lai sau vai phut",
    }.get(last_code, "")
    raise LLMError(f"LLM tra loi HTTP {last_code} {('- ' + hint) if hint else ''}: {last_detail}", last_code)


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
    story = fix_legacy_vietnamese((cfg.get("story") or "").strip())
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
            _p = cfg.get("parts") or {}
            _cps = float(_p.get("cps") or 14) or 14.0
            _est = sum(len(str(s.get("text", ""))) for s in scenes) / _cps
            _tgt = float(_p.get("seconds") or 0)
            if _tgt:
                if _est < 0.7 * _tgt:
                    log(f"[kich ban] CANH BAO: truyen chi doc ~{_est:.0f}s, ngan hon muc tieu {_tgt:.0f}s "
                        "(khong dung AI nen khong viet dai them duoc).")
                else:
                    log(f"[kich ban] Thoi luong uoc tinh: ~{_est:.0f}s / muc tieu {_tgt:.0f}s.")
            pdir.mkdir(parents=True, exist_ok=True)
            if parts_enabled(cfg):
                book = split_into_parts(scenes, cfg.get("parts") or {})
                meta = write_book(pdir, book, lang, "detected")
                set_stage("script", "done", f"{len(meta)} phan (tu chia, khong dung AI)")
                log(f"[kich ban] Khong bat AI -> tu chia {len(scenes)} canh thanh {len(meta)} phan.")
                for m in meta:
                    log(f"[kich ban] {m['title']}: {m['scenes']} canh -> {m['dir']}/scenes.json")
            else:
                archive_stale_media(pdir, scenes)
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
            "Gemini/LLM can API key. Co 2 cach: (1) dan API key vao o 'API Key' roi bam Bat dau de tu tom tat; "
            "hoac (2) khong co key thi dung nut '📋 Copy prompt tom tat + mo Gemini' — tool sinh prompt, ban dan "
            "sang gemini.google.com roi dan JSON ket qua ve o 'Dan ket qua JSON'."
        )
    n_scenes = int(llm.get("scene_count") or 0)
    hint = f" So canh mong muon: {n_scenes}." if n_scenes > 0 else ""
    lang_hint = f"Ngon ngu cua van ban goc: {LANG_NAMES.get(lang, lang)}. Hay viet 'text' bang chinh ngon ngu nay."
    extra = (cfg.get("prompt_extra") or "").strip()
    extra_block = f"\n\nYEU CAU RIENG CUA NGUOI DUNG (uu tien cao nhat):\n{extra}" if extra else ""

    # ngan sach thoi luong: 'Thoi luong moi video' (parts.seconds) duoc AI tinh ca khi khong chia part
    p_cfg = cfg.get("parts") or {}
    p_sec = float(p_cfg.get("seconds") or 0)
    p_cps = float(p_cfg.get("cps") or 14) or 14.0
    story_s = len(story) / p_cps
    if parts_enabled(cfg):
        n_want = int(p_cfg.get("count") or 0) or max(1, round(story_s / max(1.0, p_sec or 60)))
        target_total = n_want * (p_sec or 60)
    else:
        target_total = p_sec
    target_eff = min(target_total, story_s) if target_total > 0 else 0.0
    if target_total > 0:
        if story_s < target_total * 0.8:
            log(f"[kich ban] Muc tieu {target_total:.0f}s nhung truyen goc chi doc ~{story_s:.0f}s "
                f"(~{len(story)} ky tu) -> se viet toi da co the.")
        else:
            log(f"[kich ban] Thoi luong muc tieu: ~{target_eff:.0f}s (~{int(target_eff * p_cps)} ky tu, "
                f"~{max(1, round(target_eff / 6))} canh).")
    log(f"[kich ban] Ngon ngu phat hien: {LANG_NAMES.get(lang, lang)} ({lang})")
    log(f"[kich ban] Goi LLM {llm.get('model')} tai {llm.get('base_url')} ...")
    payload = {
        "model": llm.get("model"),
        "temperature": 0.7,
        "messages": [
            {"role": "system", "content": script_system(p_cfg, len(story))},
            {"role": "user", "content": lang_hint + hint + extra_block + "\n\nVAN BAN GOC:\n" + story},
        ],
    }
    url = llm.get("base_url", "").rstrip("/") + "/chat/completions"
    headers = {"Authorization": "Bearer " + key} if key else {}

    def _plain_split_fallback(note: str) -> None:
        log(f"[kich ban] {note} -> tam chia canh theo cau (chat luong thap hon; chay lai sau vai phut "
            "khi AI het qua tai de AI viet lai kich ban).")
        scenes = simple_split(story)
        pdir.mkdir(parents=True, exist_ok=True)
        if parts_enabled(cfg):
            meta = write_book(pdir, split_into_parts(scenes, cfg.get("parts") or {}), lang, "detected")
            set_stage("script", "done", f"{len(meta)} phan (tu chia, AI khong dung duoc)")
        else:
            archive_stale_media(pdir, scenes)
            scenes_path.write_text(json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8")
            write_lang(pdir, lang, "detected")
            set_stage("script", "done", f"{len(scenes)} canh (tu chia, AI khong dung duoc)")

    try:
        resp, _used_model = llm_chat(url, payload, headers, llm.get("base_url", ""), str(llm.get("model") or ""))
    except LLMError as e:
        if e.code in (429, 500, 502, 503, 504) and cfg.get("auto_split", True) and story:
            log(f"[kich ban] CANH BAO LLM: {str(e)[:200]}")
            _plain_split_fallback(f"LLM qua tai / loi tam thoi (HTTP {e.code})")
            return
        raise
    except URLError as e:
        if is_local and cfg.get("auto_split", True) and story:
            _plain_split_fallback(f"Khong ket noi duoc LLM local ({e.reason})")
            return
        raise RuntimeError(
            f"Khong ket noi duoc LLM tai {url} ({e.reason}). "
            "Kiem tra service da chay chua / URL co dung khong / co can proxy khong."
        ) from None
    content = (((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    book = parse_book(content)
    if not book:
        # co the model tra ve van ban khong phai JSON -> xin lai 1 lan chi tra JSON thuan
        log("[kich ban] LLM tra ve khong phai JSON kich ban -> xin lai 1 lan (chi tra JSON thuan).")
        payload_fix = dict(payload)
        payload_fix["messages"] = list(payload["messages"]) + [
            {"role": "assistant", "content": content or "(rong)"},
            {"role": "user", "content": "Tra loi vua roi khong phai JSON hop le. Hay tra ve DUNG mang JSON "
                                        "cua kich ban (khong giai thich, khong ```), theo dung dinh dang da yeu cau."},
        ]
        try:
            resp_f, _ = llm_chat(url, payload_fix, headers, llm.get("base_url", ""), str(llm.get("model") or ""))
            content2 = (((resp_f.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            book = parse_book(content2)
            if book:
                content = content2
                resp = resp_f
        except LLMError as e:
            if e.code in (429, 500, 502, 503, 504) and cfg.get("auto_split", True) and story:
                log(f"[kich ban] CANH BAO LLM: {str(e)[:200]}")
                _plain_split_fallback(f"LLM qua tai / loi tam thoi (HTTP {e.code})")
                return
        except Exception as ex:  # noqa: BLE001
            log(f"[kich ban] Xin lai JSON that bai: {str(ex)[:150]}")
    if not book:
        if cfg.get("auto_split", True):
            _plain_split_fallback("LLM khong tra ve JSON kich ban hop le")
            return
        raise RuntimeError("LLM khong tra ve JSON kich ban hop le.")

    def _book_stats(bk):
        ch = sum(len(sc.get("text", "")) for pp in bk for sc in pp["scenes"])
        nsc = sum(len(pp["scenes"]) for pp in bk)
        return ch, nsc, ch / p_cps

    b_chars, b_nsc, b_est = _book_stats(book)
    def _rewrite(correction: str):
        """Gui ban sua (vi du doi do dai) cho LLM; tra ve tuple (book, content, chars, n_scenes, est_s) hoac None."""
        payload2 = dict(payload)
        payload2["messages"] = list(payload["messages"]) + [
            {"role": "assistant", "content": content},
            {"role": "user", "content": correction},
        ]
        try:
            resp2, _ = llm_chat(url, payload2, headers, llm.get("base_url", ""), str(llm.get("model") or ""))
            content2 = (((resp2.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            book2 = parse_book(content2)
            if not book2:
                log("[kich ban] Ban viet lai khong phai JSON hop le -> xin lai 1 lan (chi tra JSON thuan).")
                payload2b = dict(payload2)
                payload2b["messages"] = list(payload2["messages"]) + [
                    {"role": "assistant", "content": content2 or "(rong)"},
                    {"role": "user", "content": "Tra loi vua roi khong phai JSON hop le. Hay tra ve DUNG mang JSON "
                                                "(hoac {\"parts\":[...]}) cua kich ban, khong giai thich, khong ```."},
                ]
                resp2b, _ = llm_chat(url, payload2b, headers, llm.get("base_url", ""), str(llm.get("model") or ""))
                content2 = (((resp2b.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
                book2 = parse_book(content2)
                if not book2:
                    return None
            c2, n2, e2 = _book_stats(book2)
            return book2, content2, c2, n2, e2
        except Exception as e:  # noqa: BLE001
            log(f"[kich ban] Khong xin duoc ban viet lai ({str(e)[:120]}).")
            return None

    want_chars = int(target_eff * p_cps) if target_eff else 0
    want_sc = max(1, round(target_eff / 6)) if target_eff else 0
    for rnd in range(1, 3):  # toi da 2 lan xin AI viet lai
        if not target_eff:
            break
        if b_est < 0.85 * target_eff:
            log(f"[kich ban] Lan {rnd}: kich ban ~{b_est:.0f}s ({b_chars} ky tu, {b_nsc} canh) / muc tieu "
                f"~{target_eff:.0f}s -> yeu cau AI viet day du hon ...")
            r = _rewrite(
                f"Kich ban vua roi chi co {b_nsc} canh, ~{b_chars} ky tu (~{b_est:.0f} giay doc) — THIEU so voi muc tieu "
                f"~{target_eff:.0f} giay (~{want_chars} ky tu, ~{want_sc} canh). "
                f"Hay viet lai thanh DU {want_sc} canh theo DUNG dinh dang JSON nhu cu: giu canh 1 la cau hoi hook; "
                "duyet tu dau den cuoi truyen goc, moi su kien chinh 1 canh; moi canh 70-110 ky tu (1-2 cau ngan); "
                "them hanh dong / loi thoai / khong khi CO TRONG truyen goc; KHONG bia su kien moi, KHONG ket thuc som. "
                "Chi tra ve JSON."
            )
            if not r:
                break
            book2, content2, c2, n2, e2 = r
            if e2 > b_est:
                log(f"[kich ban] Ban viet lai: ~{e2:.0f}s ({c2} ky tu, {n2} canh)")
                book, content, b_chars, b_nsc, b_est = book2, content2, c2, n2, e2
                if b_est >= 0.85 * target_eff:
                    break
            else:
                log(f"[kich ban] Ban viet lai khong dai hon (~{e2:.0f}s) -> thu lai lan nua.")
        elif b_est > 1.15 * target_eff:
            log(f"[kich ban] Lan {rnd}: kich ban ~{b_est:.0f}s ({b_chars} ky tu, {b_nsc} canh) vuot muc tieu "
                f"~{target_eff:.0f}s (>115%) -> yeu cau AI rut gon lai ...")
            r = _rewrite(
                f"Kich ban vua roi dai ~{b_chars} ky tu (~{b_est:.0f} giay doc), VUOT muc tieu "
                f"~{target_eff:.0f} giay (~{want_chars} ky tu, ~{want_sc} canh). "
                "Hay viet lai NGAN GON hon theo DUNG dinh dang JSON nhu cu: giu nguyen canh 1 la cau hoi hook va "
                "cac su kien chinh, luoc bot tu 30% do dai (gop y trung, bo chi tiet phu/mo ta dai dong), "
                f"tong 'text' phai ~{want_chars} ky tu. KHONG bia su kien moi, KHONG bo mat ket cuc. Chi tra ve JSON."
            )
            if not r:
                break
            book2, content2, c2, n2, e2 = r
            if e2 < b_est:
                log(f"[kich ban] Ban rut gon: ~{e2:.0f}s ({c2} ky tu, {n2} canh)")
                book, content, b_chars, b_nsc, b_est = book2, content2, c2, n2, e2
                if b_est <= 1.15 * target_eff:
                    break
            else:
                log(f"[kich ban] Ban rut gon khong ngan hon (~{e2:.0f}s) -> thu lai lan nua.")
        else:
            break

    def _trim_scene_list(scn: list, budget_chars: int) -> tuple:
        """AI rut gon khong duoc -> chon bot canh (AI chon chi so; su that bai thi tu cat bot deu). Giu canh dau + cuoi."""
        if len(scn) <= 2 or budget_chars <= 0:
            return scn, ""
        total = sum(len(s.get("text", "")) for s in scn)
        if total <= budget_chars:
            return scn, ""
        idxs = []
        try:
            lst = [{"i": i, "text": s.get("text", "")} for i, s in enumerate(scn)]
            payload3 = {
                "model": llm.get("model"), "temperature": 0.2,
                "messages": [
                    {"role": "system", "content":
                        "Ban la bien tap vien phim ngan. Tu danh sach canh cua mot kich ban co san, CHON cac canh "
                        "can GIU de tong do dai dat muc tieu. KHONG viet lai noi dung. Bat buoc giu canh dau tien, "
                        "canh cuoi cung va cac su kien chinh (dinh cao, ket cuc). Chi tra ve DUY NHAT mang JSON cac "
                        "so nguyen chi so canh can giu, vi du [0,1,2,5,...]."},
                    {"role": "user", "content": json.dumps(lst, ensure_ascii=False) +
                        f"\n\nTong hien tai: {total} ky tu ({len(scn)} canh). Can con khoang {budget_chars} ky tu "
                        f"(cho phep {int(budget_chars * 0.85)}-{budget_chars}). Tra ve mang JSON cac chi so canh can giu."},
                ],
            }
            resp3, _ = llm_chat(url, payload3, headers, llm.get("base_url", ""), str(llm.get("model") or ""))
            c3 = (((resp3.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            i1, i2 = c3.find("["), c3.rfind("]")
            if i1 >= 0 and i2 > i1:
                for x in json.loads(c3[i1:i2 + 1]):
                    try:
                        iv = int(x)
                    except Exception:
                        continue
                    if 0 <= iv < len(scn):
                        idxs.append(iv)
        except Exception as e:  # noqa: BLE001
            log(f"[kich ban] Nho AI chon bot canh that bai ({str(e)[:110]}).")
        idxs = sorted(set(idxs))
        if idxs and (sum(len(scn[i].get("text", "")) for i in idxs) <= budget_chars * 1.02) \
                and idxs[0] == 0 and idxs[-1] == len(scn) - 1:
            return [scn[i] for i in idxs], "AI chon giu"
        # tu cat bot deu (bo canh o giua, cach deu; luon giu canh dau + cuoi)
        kept = list(range(len(scn)))
        for _ in range(300):
            tot = sum(len(scn[i].get("text", "")) for i in kept)
            if len(kept) <= 2 or tot <= budget_chars:
                break
            avg = tot / len(kept)
            drop_n = max(1, int(round((tot - budget_chars) / max(1.0, avg))))
            drop_n = min(drop_n, len(kept) - 2)
            pos = sorted({int(round((j + 1) * len(kept) / (drop_n + 1))) for j in range(drop_n)})
            pos = [q for q in pos if 0 < q < len(kept) - 1] or [len(kept) // 2]
            kept = [v for k_, v in enumerate(kept) if k_ not in pos]
        return [scn[i] for i in kept], "tu cat bot deu"

    if target_eff and b_est > 1.15 * target_eff:
        per_part = target_eff / max(1, len(book))
        part_budget = int(per_part * p_cps * 1.08)
        new_book, removed = [], 0
        how = ""
        for pp in book:
            scn = pp.get("scenes") or []
            new_scn, how1 = _trim_scene_list(scn, part_budget)
            removed += len(scn) - len(new_scn)
            how = how1 or how
            new_book.append({**pp, "scenes": new_scn})
        if removed > 0:
            nc, nn, ne = _book_stats(new_book)
            log(f"[kich ban] GIAM DO LAI ({how}): bo {removed} canh -> ~{ne:.0f}s ({nc} ky tu, {nn} canh) "
                f"/ muc tieu {target_eff:.0f}s")
            book = new_book
            b_chars, b_nsc, b_est = nc, nn, ne

    if target_eff and b_est < 0.8 * target_eff:
        log(f"[kich ban] CANH BAO: kich ban ~{b_est:.0f}s, ngan hon muc tieu {target_eff:.0f}s "
            f"({b_chars} ky tu). Tang van ban truyen hoac chinh lai muc tieu.")
    elif target_eff and b_est > 1.15 * target_eff:
        log(f"[kich ban] CANH BAO: kich ban ~{b_est:.0f}s, dai hon muc tieu {target_eff:.0f}s "
            f"({b_chars} ky tu). Giam 'Thoi luong video' hoac chinh tay scenes.json.")
    elif target_eff:
        log(f"[kich ban] Thoi luong uoc tinh: ~{b_est:.0f}s / muc tieu {target_eff:.0f}s.")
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
    archive_stale_media(pdir, clean)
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
        for key, val in mapping.items():
            if obj.strip() == "{{" + key + "}}":
                return val  # giu nguyen kieu (seed phai la int)
        s = obj
        for key, val in mapping.items():
            s = s.replace("{{" + key + "}}", str(val))
        return s
    return obj


def prepare_workflow(workflow: dict, raw_text: str) -> tuple[dict, str]:
    """Workflow xuat tu ComfyUI (API format) chua co placeholder -> tu gan vao node chuan.
    Tra ve (workflow, ghi_chu). ghi_chu '' = da co placeholder san."""
    if "{{PROMPT}}" in raw_text:
        return workflow, ""
    nodes = workflow if isinstance(workflow, dict) else {}
    if isinstance(nodes.get("prompt"), dict):
        nodes = nodes["prompt"]
    cls = {nid: (n.get("class_type") or "") for nid, n in nodes.items() if isinstance(n, dict)}

    def first(*names):
        for nid, c in cls.items():
            if c in names:
                return nid
        return None

    ks = first("KSampler", "KSamplerAdvanced")
    save = first("SaveImage")
    if not ks or not save:
        return workflow, ("!Workflow khong co node KSampler/SaveImage theo chuan ComfyUI — "
                          "hay xuat lai bang Save (API Format) trong ComfyUI.")
    wf = json.loads(json.dumps(workflow))
    wn = wf["prompt"] if isinstance(wf.get("prompt"), dict) else wf
    kinputs = wn[ks].setdefault("inputs", {})
    for key in ("seed", "noise_seed"):
        if key in kinputs:
            kinputs[key] = "{{SEED}}"
            break
    else:
        kinputs["seed"] = "{{SEED}}"
    wn[save].setdefault("inputs", {})["filename_prefix"] = "{{PREFIX}}"

    pos = None
    link = kinputs.get("positive")
    if isinstance(link, list) and link and str(link[0]) in wn:
        pos = str(link[0])
    if not pos:
        neg = kinputs.get("negative")
        neg_id = str(neg[0]) if isinstance(neg, list) and neg else ""
        pos = next((nid for nid, c in cls.items() if c in ("CLIPTextEncode", "BNK_CLIPTextEncodeAdvanced") and nid != neg_id), None)
    note = ""
    if pos:
        wn[pos].setdefault("inputs", {})["text"] = "{{PROMPT}}"
        note = (f"Workflow khong co placeholder -> tu gan: prompt vao node {pos}, "
                f"seed vao node {ks}, ten file vao node {save}.")
    else:
        note = ("!" + "Workflow thieu placeholder {{PROMPT}} va khong tim thay node prompt de tu gan. "
                "Xuat lai workflow tu ComfyUI o dinh dang API, hoac sua tay: o prompt dan {{PROMPT}}, "
                "o seed dan {{SEED}}, o filename_prefix dan {{PREFIX}}.")
    return wf, note


def _api_retry(fn, attempts: int = 4, base_delay: float = 2.0):
    """Goi fn() co retry/backoff cho HTTP 429/5xx va loi mang (timeout, dut ket noi)."""
    last = None
    for i in range(attempts):
        try:
            return fn()
        except HTTPError as e:
            code = e.code
            if code in (429, 500, 502, 503, 504) and i < attempts - 1:
                delay = base_delay * (2 ** i)
                log(f"[ve tranh] API HTTP {code} -> thu lai sau {delay:.0f}s ({i + 1}/{attempts})")
                time.sleep(delay)
                last = e
                continue
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            hint = {
                401: "API key sai hoac khong co quyen",
                402: "Tai khoan het tien",
                403: "API key khong duoc dung model nay",
                404: "Model khong ton tai voi key nay (vd Imagen 3.0 da bi go khoi API) — doi Nguon ve anh sang 'Gemini image' hoac dung 'ComfyUI local'",
                429: "Het han muc (quota) tao anh cua key nay — bat billing cho key hoac doi sang ComfyUI local",
            }.get(code, "")
            raise RuntimeError(f"API ve anh tra loi HTTP {code}{(' - ' + hint) if hint else ''}: {detail}") from None
        except Exception as e:
            if i < attempts - 1:
                delay = base_delay * (2 ** i)
                log(f"[ve tranh] Loi mang ({e}) -> thu lai sau {delay:.0f}s ({i + 1}/{attempts})")
                time.sleep(delay)
                last = e
                continue
            raise
    if last:
        raise last


def generate_image_api(provider: str, img: dict, key: str, prompt: str, ratio: str) -> bytes:
    """Tao 1 anh qua API (Gemini Imagen / OpenAI) va tra ve bytes anh."""
    import base64

    provider = (provider or "").strip().lower()
    if provider in ("gemini", "imagen"):
        base = (img.get("api_base") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        model = (img.get("model") or "imagen-3.0-generate-002").strip()
        ar = {"9:16": "9:16", "16:9": "16:9", "1:1": "1:1", "3:4": "3:4", "4:5": "3:4"}.get(ratio, "9:16")
        url = f"{base}/models/{model}:predict?key={key}"
        payload = {"instances": [{"prompt": prompt}],
                   "parameters": {"sampleCount": 1, "aspectRatio": ar}}
        try:
            resp = http_json(url, payload, headers=None, timeout=240)
        except HTTPError as e:
            if e.code == 404:
                # Imagen 3.0 da bi go khoi API voi key moi -> thu model Gemini image
                log(f"[ve tranh] {model} khong ton tai voi key nay -> thu 'Gemini image' (gemini-2.5-flash-image).")
                return generate_image_api("gemini-image", dict(img, model="gemini-2.5-flash-image"), key, prompt, ratio)
            raise
        preds = resp.get("predictions") or []
        if not preds:
            raise RuntimeError(f"Imagen khong tra ve anh: {str(resp)[:300]}")
        b64 = preds[0].get("bytesBase64Encoded") or ""
        if not b64:
            raise RuntimeError(f"Imagen tra ve du lieu la: {str(preds[0])[:200]}")
        return base64.b64decode(b64)
    if provider == "openai":
        base = (img.get("api_base") or "https://api.openai.com/v1").rstrip("/")
        model = (img.get("model") or "gpt-image-1").strip()
        size = {"9:16": "1024x1536", "16:9": "1536x1024", "1:1": "1024x1024",
                "3:4": "1024x1536", "4:5": "1024x1536"}.get(ratio, "1024x1536")
        payload = {"model": model, "prompt": prompt, "size": size, "n": 1}
        if model.startswith("dall-e"):
            payload["response_format"] = "b64_json"
        resp = http_json(base + "/images/generations", payload,
                         {"Authorization": "Bearer " + key}, timeout=240)
        data = resp.get("data") or []
        if not data:
            raise RuntimeError(f"OpenAI khong tra ve anh: {str(resp)[:300]}")
        item = data[0]
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"])
        if item.get("url"):
            with urlopen(item["url"], timeout=120) as r:
                return r.read()
        raise RuntimeError("Khong doc duoc du lieu anh tu OpenAI.")
    if provider in ("gemini-image", "gemini_image", "nano", "nano-banana"):
        base = (img.get("api_base") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        model = (img.get("model") or "").strip()
        if not model or model.startswith("imagen"):
            model = "gemini-2.5-flash-image"
        text = prompt
        if ratio:
            text += f"\n\n(Vẽ ảnh bố cục {ratio}, chất lượng cao.)"
        url = f"{base}/models/{model}:generateContent?key={key}"
        payload = {"contents": [{"parts": [{"text": text}]}]}
        resp = http_json(url, payload, headers=None, timeout=240)
        cands = resp.get("candidates") or []
        parts = (((cands[0] or {}).get("content") or {}).get("parts") or []) if cands else []
        for part in parts:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"])
        raise RuntimeError(f"Gemini image khong tra ve anh: {str(resp)[:300]}")
    raise RuntimeError(f"Nha cung cap ve anh khong ho tro: {provider}")


def styled_prompt(cfg: dict, sc: dict) -> str:
    """Noi prompt cua canh voi style ảnh (tieng Anh) de moi tranh cung mot phong cach."""
    p = str(sc.get("prompt") or "").strip() or str(sc.get("text") or "").strip()
    img = cfg.get("image") or {}
    style = str(img.get("style") or "").strip()
    if not style:
        return p
    if style.lower() in p.lower():
        return p
    return f"{p}, {style}" if p else style


def stage_images(cfg: dict, pdir: Path) -> None:
    set_stage("images", "running")
    img = cfg["image"]
    scenes = json.loads((pdir / "scenes.json").read_text(encoding="utf-8"))
    idir = pdir / "images"
    idir.mkdir(parents=True, exist_ok=True)
    provider = str(img.get("provider") or "comfyui").strip().lower()
    total = len(scenes)
    if not img.get("enabled"):
        existing = sorted(p.name for p in idir.glob("*.png"))
        if existing:
            set_stage("images", "skipped", f"dung {len(existing)} anh co san")
            log(f"[ve tranh] Bo qua: dung {len(existing)} anh co san.")
        else:
            set_stage("images", "skipped", "chua bat ve tranh, bo qua")
            log("[ve tranh] Bo qua: chua bat ve tranh (se dung anh tam neu co).")
        return

    # ---- API tao anh (Gemini Imagen / Gemini image / OpenAI): KHONG can ComfyUI/GPU ----
    if provider in ("gemini", "imagen", "gemini-image", "gemini_image", "openai"):
        missing = [(idx, sc) for idx, sc in enumerate(scenes, 1)
                   if not (idir / f"{idx:02d}.png").is_file()]
        if not missing:
            set_stage("images", "skipped", f"dung {total} anh co san")
            log(f"[ve tranh] Bo qua: da co du {total} anh.")
            return
        key = (img.get("api_key") or "").strip() or str((cfg.get("llm") or {}).get("api_key") or "").strip()
        if not key:
            raise RuntimeError("Chua co API key de ve anh. Dien 'API key ve anh' "
                               "(hoac dung chung key Gemini o phan LLM).")
        ratio = str(cfg.get("ratio") or "9:16")
        try:
            conc = max(1, min(8, int(img.get("concurrency") or 1)))
        except Exception:
            conc = 1
        if len(missing) < total:
            log(f"[ve tranh] Da co {total - len(missing)}/{total} anh -> chi ve {len(missing)} anh con thieu.")
        if conc > 1:
            log(f"[ve tranh] Ve song song {conc} anh cung luc (canh han muc RPM cua key).")

        import threading
        fail_evt = threading.Event()
        lock = threading.Lock()
        initial_done = total - len(missing)
        counter = {"done": initial_done}
        t0 = time.time()
        set_stage("images", "running", f"{initial_done}/{total} cảnh",
                  progress=initial_done / total if total else 0)

        def draw_one(idx: int, sc: dict) -> None:
            if STOP_EVENT.is_set() or fail_evt.is_set():
                return
            prompt = styled_prompt(cfg, sc)
            log(f"[ve tranh] Canh {idx}/{total} (API {provider}) ...")
            data = _api_retry(lambda: generate_image_api(provider, img, key, prompt, ratio))
            (idir / f"{idx:02d}.png").write_bytes(data)
            with lock:
                counter["done"] += 1
                done = counter["done"]
                pct = int(done * 100 / total) if total else 100
                remaining = total - done
                newly = done - initial_done
                note = f"{done}/{total} cảnh · {pct}%"
                if remaining > 0 and newly > 0:
                    elapsed = time.time() - t0
                    eta = elapsed / newly * remaining
                    note += f" · còn ~{eta:.0f}s"
                set_stage("images", "running", note, progress=done / total if total else 1)

        err = None
        try:
            if conc <= 1:
                for idx, sc in missing:
                    draw_one(idx, sc)
            else:
                from concurrent.futures import ThreadPoolExecutor, as_completed
                with ThreadPoolExecutor(max_workers=conc) as ex:
                    futs = [ex.submit(draw_one, idx, sc) for idx, sc in missing]
                    try:
                        for f in as_completed(futs):
                            f.result()
                    except Exception:
                        fail_evt.set()
                        for f in futs:
                            f.cancel()
                        raise
        except Exception as e:  # noqa: BLE001
            err = e
        if err is not None:
            log(f"[ve tranh] LOI API ve anh: {err}")
            raise RuntimeError(f"Ve tranh bang API loi: {err} "
                               "— sua API key/model/quota, hoac chuyen Nguon ve anh sang ComfyUI local roi bam Bat dau lai.")
        set_stage("images", "done", f"{total} anh (API {provider})", progress=1)
        log(f"[ve tranh] OK: {total} anh da tao bang API {provider}.")
        return

    # ---- ComfyUI local (workflow SDXL) ----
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
    wf_text = wf_path.read_text(encoding="utf-8")
    try:
        workflow = json.loads(wf_text)
    except Exception as ex:
        raise RuntimeError(f"File workflow khong phai JSON hop le: {wf_path} ({ex})")
    workflow, wf_note = prepare_workflow(workflow, wf_text)
    if wf_note.startswith("!"):
        raise RuntimeError(wf_note[1:])
    if wf_note:
        log("[ve tranh] " + wf_note)
    base = img.get("base_url", "").rstrip("/")
    seed0 = int(img.get("seed") or 0)
    for idx, sc in enumerate(scenes, 1):
        if STOP_EVENT.is_set():
            raise RuntimeError("Da dung theo yeu cau.")
        log(f"[ve tranh] Canh {idx}/{total} ...")
        wf = _fill(workflow, {
            "PROMPT": styled_prompt(cfg, sc),
            "SEED": seed0 + idx if seed0 else 0,
            "PREFIX": f"scene_{idx:02d}",
        })
        client_id = uuid.uuid4().hex
        try:
            resp = http_json(base + "/prompt", {"prompt": wf, "client_id": client_id}, timeout=60)
        except URLError as e:
            raise RuntimeError(
                f"Khong ket noi duoc ComfyUI tai {base} ({getattr(e, 'reason', e)}) — "
                "mo ComfyUI (chay run_nvidia_gpu.bat) truoc khi bam Bat dau."
            ) from None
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


def parse_srt(path: Path) -> list:
    """Doc file .srt -> [(index, time_line, text_da_gop)]"""
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    cues = []
    for block in re.split(r"\r?\n\s*\r?\n", raw.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) >= 3 and "-->" in lines[1]:
            cues.append((lines[0], lines[1], " ".join(lines[2:])))
    return cues


def _wrap_en(text: str, width: int = 42) -> list:
    import textwrap

    parts = textwrap.wrap(text, width=width, break_long_words=False, break_on_hyphens=False)
    return parts or [text]


def _translate_batch(cfg: dict, batch: list, before: str = "", after: str = "") -> list | None:
    """Dich 1 lo cue sang tieng Anh; tra ve list cung do dai hoac None neu that bai."""
    llm = cfg.get("llm") or {}
    base = (llm.get("base_url") or "").rstrip("/")
    key = (llm.get("api_key") or "").strip()
    model = str(llm.get("model") or "").strip()
    url = base + "/chat/completions"
    headers = {"Authorization": "Bearer " + key} if key else {}
    sys_p = (
        "You are a professional subtitle translator. Translate each subtitle cue into natural, concise "
        "English suitable for on-screen subtitles. The cues are consecutive fragments of ONE continuous "
        "story; read the neighboring context lines to get the meaning right, but translate ONLY the cues "
        "in the JSON array. Keep proper names consistent (use the standard English form if well known). "
        "Do not add or drop meaning. Return ONLY a JSON array of strings with EXACTLY "
        f"{len(batch)} items, same order, one translation per item, no numbering, no commentary."
    )
    ctx = ""
    if before:
        ctx += f"Previous cue (context only, do NOT translate): {before}\n"
    if after:
        ctx += f"Next cue (context only, do NOT translate): {after}\n"
    payload = {
        "model": llm.get("model"),
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": sys_p},
            {"role": "user", "content": (ctx + "\n" if ctx else "") + "Cues to translate (JSON array):\n"
                                        + json.dumps(batch, ensure_ascii=False)},
        ],
    }
    for _attempt in range(2):
        try:
            resp, _ = llm_chat(url, payload, headers, llm.get("base_url", ""), model)
        except Exception as e:  # noqa: BLE001
            log(f"[phu de] Goi LLM dich loi: {str(e)[:150]}")
            continue
        content = (((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        a, b = content.find("["), content.rfind("]")
        if a >= 0 and b > a:
            try:
                arr = json.loads(content[a:b + 1])
            except Exception:
                arr = None
            if isinstance(arr, list) and len(arr) == len(batch) and all(isinstance(x, str) for x in arr):
                return [x.strip() for x in arr]
        payload["messages"] = list(payload["messages"]) + [
            {"role": "assistant", "content": content or "(rong)"},
            {"role": "user", "content": f"Hay tra ve DUNG mang JSON gom {len(batch)} chuoi tieng Anh, "
                                        "cung thu tu, chi JSON, khong giai thich."},
        ]
    return None


def translate_srt(cfg: dict, pdir: Path, dst_lang: str = "en") -> str:
    """Tao ban phu de tieng Anh song song (subtitles_en.srt) cung moc thoi gian voi subtitles.srt."""
    pdir = Path(pdir)
    src = pdir / "subtitles.srt"
    if not src.is_file():
        return ""
    dst = pdir / f"subtitles_{dst_lang}.srt"
    if dst.is_file() and dst.stat().st_mtime >= src.stat().st_mtime:
        return str(dst)
    lang = read_lang(pdir, None, "vi")
    if lang == dst_lang:
        return ""  # kich ban da la tieng Anh -> khong can ban dich
    llm = cfg.get("llm") or {}
    if not llm.get("enabled") and not (llm.get("api_key") or "").strip():
        log("[phu de] Bo qua ban tieng Anh (chua bat AI / chua co API key).")
        return ""
    cues = parse_srt(src)
    if not cues:
        return ""
    texts = [c[2] for c in cues]
    log(f"[phu de] Dich {len(texts)} cau phu de sang tieng Anh ({dst_lang}) ...")
    out = []
    B = 30
    for i in range(0, len(texts), B):
        batch = texts[i:i + B]
        before = texts[i - 1] if i > 0 else ""
        after = texts[i + len(batch)] if i + len(batch) < len(texts) else ""
        tr = _translate_batch(cfg, batch, before, after)
        if tr is None:
            # thu lai tung cau de khong mat ca lo
            tr = []
            for k, t in enumerate(batch):
                b1 = texts[i + k - 1] if i + k > 0 else ""
                a1 = texts[i + k + 1] if i + k + 1 < len(texts) else ""
                one = _translate_batch(cfg, [t], b1, a1)
                tr.append(one[0] if one else t)
        out.extend(tr)
    lines = []
    for k, ((_idx, tline, _orig), en) in enumerate(zip(cues, out), 1):
        lines.append(str(k))
        lines.append(tline)
        lines.append("\n".join(_wrap_en(en)))
        lines.append("")
    dst.write_text("\n".join(lines), encoding="utf-8-sig")
    log(f"[phu de] Da tao ban tieng Anh: {dst}")
    return str(dst)


def capcut_projects_dir():
    """Thu muc draft cua CapCut/Jianying PC neu co, khong co -> None."""
    appdata = Path(os.environ.get("APPDATA", ""))
    for c in (appdata / "CapCut" / "User Data" / "Projects" / "Comfy",
              appdata / "JianyingPro" / "User Data" / "Projects" / "Comfy"):
        if c.is_dir():
            return c
    return None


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
        "--cps", str(float((cfg.get("parts") or {}).get("cps") or 14)),
    ]
    name = draft_name or str(cfg.get("draft_name") or "").strip() or pretty_name(pdir)
    if name:
        cmd += ["--draft-name", name]
    out_dir = str(cfg.get("output_dir") or "").strip()
    if out_dir:
        cmd += ["--output-dir", out_dir]
    elif not capcut_projects_dir():
        # Khong can CapCut PC: luu draft ngay trong thu muc du an
        out_dir = str(pdir / "draft")
        cmd += ["--output-dir", out_dir]
        log(f"[draft] Khong thay thu muc CapCut PC -> luu draft trong thu muc du an: {out_dir}")
    if cfg.get("replace", True):
        cmd += ["--replace"]
    rc = run_cmd(cmd, HERE, "draft")
    if rc != 0:
        raise RuntimeError(f"draft_builder thoat voi ma loi {rc}")
    srt = pdir / "subtitles.srt"
    srt_en = ""
    try:
        srt_en = translate_srt(cfg, pdir, "en")
    except Exception as e:  # noqa: BLE001
        log(f"[phu de] Khong tao duoc ban tieng Anh: {str(e)[:150]}")
    res = {
        "project_dir": str(pdir),
        "draft_name": name or pdir.name,
        "output_dir": out_dir or str(capcut_projects_dir() or ""),
        "srt": str(srt) if srt.exists() else "",
        "srt_en": srt_en,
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
        # Buoc nao dang tat thi tao media TAM anh mau de van ra duoc draft (KHONG tao audio im lang)
        tts_on = bool((cfg.get("tts") or {}).get("enabled"))
        img_on = bool((cfg.get("image") or {}).get("enabled"))
        if parts_enabled(cfg) and list_part_dirs(pdir):
            dirs = list_part_dirs(pdir)
            log(f"=== CHIA PART: {len(dirs)} phan -> moi phan 1 draft/video rieng ===")
            if not tts_on:
                log("[he thong] Khong tao giong doc -> do dai moi canh uoc tinh theo so chu (SRT khop video anh).")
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
            if not img_on:
                _, n_i = fill_missing_media_all(cfg, pdir, do_audio=False, do_image=True)
                if n_i:
                    log(f"[he thong] Chua bat ve tranh -> tao {n_i} anh mau tam.")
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


def comfyui_find_root(cfg: dict):
    """Tim thu muc ComfyUI (co run_nvidia_gpu.bat) tren may."""
    cands = []
    d = str((cfg.get("image") or {}).get("comfyui_dir") or "").strip()
    if d:
        cands.append(Path(d).expanduser())
    home = Path.home()
    for p in (Path("D:/ComfyUI"), Path("C:/ComfyUI"), Path("E:/ComfyUI"), Path("F:/ComfyUI"),
              home / "ComfyUI", home / "Desktop" / "ComfyUI", HERE.parent / "ComfyUI"):
        cands.append(p)
    for drv in ("C:", "D:", "E:", "F:"):
        try:
            for sub in Path(drv + "/").iterdir():
                if sub.is_dir() and "comfy" in sub.name.lower():
                    cands.append(sub)
        except Exception:
            pass
    seen = set()
    for c in cands:
        try:
            key = str(c.resolve()).lower()
        except Exception:
            key = str(c).lower()
        if key in seen:
            continue
        seen.add(key)
        for bat in (c / "run_nvidia_gpu.bat", c / "ComfyUI" / "run_nvidia_gpu.bat"):
            if bat.is_file():
                return c
    return None


def ensure_comfyui(cfg: dict, wait_s: int = 180) -> bool:
    """Neu ComfyUI chua chay -> tu mo run_nvidia_gpu.bat roi cho den khi cong 8188 tra loi."""
    base = (str((cfg.get("image") or {}).get("base_url") or "http://127.0.0.1:8188")).strip().rstrip("/")
    if probe(base, 1.0):
        return True
    root = comfyui_find_root(cfg)
    if not root:
        return False
    bat = root / "run_nvidia_gpu.bat"
    if not bat.is_file():
        bat = root / "ComfyUI" / "run_nvidia_gpu.bat"
    log(f"[comfyui] ComfyUI chua chay -> tu mo: {bat}")
    try:
        subprocess.Popen(["cmd", "/c", "start", "", str(bat)], cwd=str(bat.parent))
    except Exception as e:
        log(f"[comfyui] Khong mo duoc ComfyUI: {e}")
        return False
    for i in range(max(1, wait_s // 2)):
        time.sleep(2)
        if probe(base, 1.0):
            log(f"[comfyui] ComfyUI da san sang ({base}).")
            return True
        if i and i % 15 == 0:
            log(f"[comfyui] dang cho ComfyUI khoi dong ... (~{i * 2}s)")
    return probe(base, 1.0)


def comfyui_try_setup(cfg: dict) -> tuple:
    """Tu tao workflow API toi thieu (SDXL) tu model co san trong ComfyUI. Tra (duong_dan_json, loi)."""
    img = cfg.get("image") or {}
    base = (str(img.get("base_url") or "http://127.0.0.1:8188")).strip().rstrip("/")
    try:
        with urlopen(base + "/object_info/CheckpointLoaderSimple", timeout=15) as r:
            info = json.loads(r.read().decode("utf-8"))
        req = (((info.get("CheckpointLoaderSimple") or {}).get("input") or {}).get("required") or {})
        names = ((req.get("ckpt_name") or [None])[0]) or []
    except Exception as e:  # noqa: BLE001
        return "", f"khong doc duoc danh sach model ComfyUI ({e})"
    if not names:
        return "", "ComfyUI chua co model nao trong models/checkpoints"

    def score(n):
        lo = str(n).lower()
        return (0 if ("xl" in lo or "juggernaut" in lo) else 1,
                0 if lo.endswith(".safetensors") else 1, lo)

    ckpt = sorted(names, key=score)[0]
    wf = {
        "3": {"class_type": "KSampler", "inputs": {
            "seed": "{{SEED}}", "steps": 28, "cfg": 6.5, "sampler_name": "dpmpp_2m",
            "scheduler": "karras", "denoise": 1, "model": ["4", 0], "positive": ["6", 0],
            "negative": ["7", 0], "latent_image": ["5", 0]}},
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": 832, "height": 1216, "batch_size": 1}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{PROMPT}}", "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {
            "text": "blurry, ugly, deformed, extra limbs, text, watermark, low quality", "clip": ["4", 1]}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "{{PREFIX}}", "images": ["8", 0]}},
    }
    outp = HERE / "workflow_api.json"
    outp.write_text(json.dumps(wf, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"[comfyui] Da tu tao workflow API (model {ckpt}) -> {outp}")
    return str(outp), ""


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
    problems = []
    img = cfg.get("image")
    if isinstance(img, dict):
        provider = str(img.get("provider") or "comfyui").strip().lower()
        if provider in ("gemini", "imagen", "gemini-image", "gemini_image", "openai"):
            key = (img.get("api_key") or "").strip() or str((cfg.get("llm") or {}).get("api_key") or "").strip()
            if not key:
                if img.get("enabled"):
                    problems.append(
                        "Da bat 'Ve tranh bang AI' (nguon API " + provider + ") nhung chua co API key. "
                        "Dien 'API key ve anh' hoac doi Nguon ve anh sang 'ComfyUI local'.")
                img["enabled"] = False
            else:
                if not img.get("enabled"):
                    img["enabled"] = True
                    log(f"[he thong] Co API key ve anh -> tu bat ve tranh bang API {provider} (khong can ComfyUI/GPU).")
        elif provider == "comfyui":
            base = (str(img.get("base_url") or "http://127.0.0.1:8188")).strip().rstrip("/")
            wf = (img.get("workflow_file") or "").strip()
            wf_ok = bool(wf) and Path(wf).expanduser().is_file()
            # Tu dong: chua co workflow / ComfyUI chua chay / chua tick Bat -> tu mo ComfyUI + tu tao workflow
            if img.get("auto_setup", True) and ((not wf_ok) or (not probe(base, 0.8)) or (not img.get("enabled"))):
                if ensure_comfyui(cfg):
                    if not wf_ok:
                        new_wf, why = comfyui_try_setup(cfg)
                        if new_wf:
                            img["workflow_file"] = new_wf
                            wf, wf_ok = new_wf, True
                        else:
                            log(f"[comfyui] Khong tu tao duoc workflow: {why}")
                    if wf_ok:
                        img["enabled"] = True
                        log("[he thong] Da tu dong cau hinh ve tranh ComfyUI (workflow + Bat).")
            if img.get("enabled"):
                if not wf:
                    problems.append(
                        "Da bat 'Ve tranh bang AI' (ComfyUI local) nhung o 'File workflow' dang trong. "
                        "Chon file .json xuat tu ComfyUI bang Save (API Format), hoac bo tick 'Bat' neu muon dung anh tam.")
                elif not Path(wf).expanduser().is_file():
                    problems.append(
                        "Da bat 'Ve tranh bang AI' nhung KHONG TIM THAY file workflow: " + wf +
                        " . Kiem tra lai duong dan (may moi thuong khac o dia), hoac bo tick 'Bat' neu muon dung anh tam.")
                elif base and not probe(base, 1.0):
                    problems.append(
                        "Khong ket noi duoc ComfyUI tai " + base +
                        ". Hay mo ComfyUI truoc (chay run_nvidia_gpu.bat) roi bam Bat dau lai.")
        if not img.get("enabled") and not problems:
            log("[he thong] Buoc VE TRANH dang TAT -> se dung ANH TAM (khong phai tranh AI). "
                "Muon ve that: chon Nguon ve anh + tick 'Bat'.")
    tts = cfg.get("tts")
    if isinstance(tts, dict) and tts.get("enabled"):
        ra = (tts.get("ref_audio") or "").strip()
        if not ra or not Path(ra).expanduser().is_file():
            problems.append(
                "Da bat 'Tao giong doc' (GPT-SoVITS) nhung file giong mau khong ton tai: " + (ra or "(trong)") +
                ". Chon lai file .wav 5-10s trong muc 'Tao giong doc', hoac bo tick 'Bat'.")
        else:
            base = (tts.get("base_url") or "").strip()
            if base and not probe(base, 1.0):
                problems.append(
                    "Khong ket noi duoc GPT-SoVITS tai " + base +
                    ". Hay chay api_v2.py (cong 9880) truoc, hoac bo tick 'Bat'.")
    cfg["_problems"] = problems
    return cfg


def check_setup(cfg: dict) -> list:
    """Kiem tra 3 duong dan + service, tra ve danh sach muc de hien thi truoc khi chay."""
    import wave

    out = []

    def add(name, level, msg, ok):
        out.append({"name": name, "level": level, "msg": msg, "ok": ok})

    root = Path(str(cfg.get("project_dir") or ".")).expanduser()
    try:
        root.mkdir(parents=True, exist_ok=True)
        test = root / ".write_test"
        test.write_text("x", encoding="utf-8")
        test.unlink()
        add("Thu muc du an", "ok", str(root), True)
    except Exception as ex:
        add("Thu muc du an", "err", f"{root} -> khong ghi duoc ({ex})", False)

    od = (cfg.get("output_dir") or "").strip()
    if od:
        p = Path(od).expanduser()
        add("Thu muc xuat draft", "ok" if p.is_dir() else "warn",
            f"{p} ({'co san' if p.is_dir() else 'chua ton tai - se tao khi chay'})", p.is_dir())
    else:
        found = capcut_projects_dir()
        add("Thu muc CapCut", "ok",
            str(found) if found else "khong thay CapCut PC (khong bat buoc) -> draft se luu trong thu muc du an/draft", True)

    tts = cfg.get("tts") or {}
    if not tts.get("enabled"):
        add("Giong mau (GPT-SoVITS)", "skip", "dang tat buoc tao giong doc", True)
    else:
        ra = (tts.get("ref_audio") or "").strip()
        p = Path(ra).expanduser() if ra else None
        if not ra or not p.is_file():
            add("Giong mau (GPT-SoVITS)", "err", f"khong thay file: {ra or '(trong)'}", False)
        else:
            dur = 0.0
            try:
                if p.suffix.lower() == ".wav":
                    with wave.open(str(p), "rb") as w:
                        dur = w.getnframes() / float(w.getframerate() or 1)
                add("Giong mau (GPT-SoVITS)", "ok", (f"{p.name} — {dur:.1f}s" if dur else p.name), True)
                if dur and (dur < 3 or dur > 12):
                    add("Do dai giong mau", "warn", f"{dur:.1f}s — nen dung 5-10s de giong on dinh", False)
            except Exception as ex:
                add("Giong mau (GPT-SoVITS)", "warn", f"{p.name} — khong doc duoc wav ({ex})", True)
        if not (tts.get("prompt_text") or "").strip():
            add("Cau noi trong file mau", "warn",
                "dang trong — GPT-SoVITS can dung cau nay de bam giong (nhap dung y nguyen van)", False)
        base = (tts.get("base_url") or "").strip()
        alive = bool(base) and probe(base, 0.8)
        add("Service GPT-SoVITS", "ok" if alive else "warn",
            f"{base} {'dang chay' if alive else 'chua thay (mo api_v2.py cong 9880)'}", alive)

    img = cfg.get("image") or {}
    provider = str(img.get("provider") or "comfyui").strip().lower()
    if not img.get("enabled"):
        add("Ve tranh", "skip", "dang tat buoc ve tranh", True)
    elif provider in ("gemini", "imagen", "gemini-image", "gemini_image", "openai"):
        key = (img.get("api_key") or "").strip() or str((cfg.get("llm") or {}).get("api_key") or "").strip()
        default_model = {"openai": "gpt-image-1", "gemini-image": "gemini-2.5-flash-image",
                         "gemini_image": "gemini-2.5-flash-image"}.get(provider, "imagen-3.0-generate-002")
        model = (img.get("model") or default_model).strip()
        add(f"Ve tranh (API {provider})", "ok" if key else "err",
            f"{model} — {'da co API key' if key else 'thieu API key (dien o phan Ve tranh hoac LLM)'}", bool(key))
    else:
        wf = (img.get("workflow_file") or "").strip()
        p = Path(wf).expanduser() if wf else None
        if not wf or not p.is_file():
            add("Workflow ComfyUI", "err", f"khong thay file: {wf or '(trong)'}", False)
        else:
            try:
                raw = p.read_text(encoding="utf-8")
                _wf, note = prepare_workflow(json.loads(raw), raw)
                if note.startswith("!"):
                    add("Workflow ComfyUI", "err", f"{p.name} — {note[1:]}", False)
                else:
                    add("Workflow ComfyUI", "ok", f"{p.name} — {note or 'da co placeholder san'}", True)
            except Exception as ex:
                add("Workflow ComfyUI", "err", f"{p.name} — khong phai JSON hop le ({ex})", False)
        base = (img.get("base_url") or "").strip()
        alive = bool(base) and probe(base, 0.8)
        add("Service ComfyUI", "ok" if alive else "warn",
            f"{base} {'dang chay' if alive else 'chua thay (chay main.py cong 8188)'}", alive)

    llm = cfg.get("llm") or {}
    if not llm.get("enabled"):
        add("AI tom tat", "skip", "dang tat — se tu chia canh theo cau", True)
    else:
        base = (llm.get("base_url") or "").strip()
        host = urlparse(base).hostname or ""
        if is_local_host(host):
            alive = probe(base, 0.8)
            add("AI tom tat", "ok" if alive else "warn",
                f"{base} {'dang chay' if alive else 'chua thay model local -> se tu chia canh'}", alive)
        else:
            key = (llm.get("api_key") or "").strip()
            add("AI tom tat", "ok" if key else "err",
                f"{host} — {'da co API key' if key else 'thieu API key'}", bool(key))
    return out


def start_job(cfg: dict) -> tuple[bool, str]:
    with LOCK:
        if STATE["state"] in ("running", "stopping"):
            return False, "Dang chay mot tien trinh khac."
        STOP_EVENT.clear()
        STATE["state"] = "running"
        STATE["stages"] = {k: {"status": "pending", "note": "", "progress": 0} for k in STEP_NAMES}
        STATE["logs"] = []
        STATE["result"] = None
        STATE["started_at"] = time.time()
        STATE["finished_at"] = None
    cfg = prepare_cfg(cfg)
    problems = cfg.pop("_problems", None) or []
    try:
        save_config(cfg)
    except Exception:
        pass
    if problems:
        with LOCK:
            STATE["state"] = "error"
            STATE["finished_at"] = time.time()
            for p in problems:
                STATE["logs"].append("[LOI] " + p)
            for k in STEP_NAMES:
                STATE["stages"][k]["status"] = "pending"
            if any("ComfyUI" in p or "workflow" in p or "ve tranh" in p or "API key" in p for p in problems):
                STATE["stages"]["images"]["status"] = "error"
                STATE["stages"]["images"]["note"] = "chua cau hinh duoc"
            if any("giong doc" in p or "GPT-SoVITS" in p for p in problems):
                STATE["stages"]["tts"]["status"] = "error"
                STATE["stages"]["tts"]["note"] = "chua cau hinh duoc"
        return False, "Khong the bat dau:\n- " + "\n- ".join(problems)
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


def preview_cmd(cfg: dict, d) -> list:
    """Lenh ffmpeg dung MP4 cho 1 thu muc (1 phan hoac ca truyen)."""
    return [
        sys.executable, str(HERE / "preview_video.py"),
        "--project-dir", str(d),
        "--width", str(int(cfg.get("width") or 1080)),
        "--height", str(int(cfg.get("height") or 1920)),
        "--fps", str(int(cfg.get("fps") or 30)),
        "--zoom-start", str(cfg.get("zoom_start") or 1.0),
        "--zoom-end", str(cfg.get("zoom_end") or 1.04),
        "--fit", str(cfg.get("fit") or "crop"),
        "--cps", str(float((cfg.get("parts") or {}).get("cps") or 14)),
    ]


def preview_fresh(d) -> bool:
    """MP4 da co va moi hon moi file cua du an (khong can render lai)."""
    from pathlib import Path as _P

    d = _P(d)
    out = d / "preview.mp4"
    if not out.is_file():
        return False
    mt = out.stat().st_mtime
    files = [d / "scenes.json"]
    files += list((d / "audio").glob("*")) + list((d / "images").glob("*"))
    for p in files:
        if p.is_file() and p.stat().st_mtime > mt:
            return False
    return True


# ----------------------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "StoryVideoTool/1.0"

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str, headers: dict = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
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
        elif self.path == "/api/check":
            self._json({"checks": check_setup(load_config())})
        elif self.path.startswith("/api/get"):
            q = parse_qs(urlparse(self.path).query)
            raw = (q.get("path") or [""])[0]
            cfg = load_config()
            base = Path(str(cfg.get("project_dir") or ".")).expanduser().resolve()
            try:
                p = Path(raw).expanduser().resolve()
                ok = p.is_file() and (p == base or base in p.parents)
            except Exception:
                ok = False
            if not ok:
                self._json({"error": "not found"}, 404)
                return
            name = (q.get("name") or [p.name])[0] or p.name
            suf = p.suffix.lower()
            ctype = "video/mp4" if suf == ".mp4" else "application/zip" if suf == ".zip" else "application/octet-stream"
            self._send(200, p.read_bytes(), ctype,
                       {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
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
                    "--cps", str(float((cfg.get("parts") or {}).get("cps") or 14)),
                ]
                rc = run_cmd(cmd, HERE, "preview")
                out = d / "preview.mp4"
                outs.append({"path": str(out), "exists": out.exists(), "rc": rc, "part": d.name})
            ok = all(o["rc"] == 0 for o in outs)
            self._json({"ok": ok, "count": len(outs), "items": outs,
                        "path": outs[0]["path"] if len(outs) == 1 else "",
                        "exists": outs[0]["exists"] if len(outs) == 1 else True})
        elif self.path == "/api/download":
            cfg = load_config()
            if STATE["state"] in ("running", "stopping"):
                self._json({"ok": False, "msg": "Dang chay tien trinh — doi xong roi bam Tai ve."}, 409)
                return
            pdir = resolve_project_dir(cfg)
            dirs = list_part_dirs(pdir) if parts_enabled(cfg) else []
            targets = dirs or ([pdir] if (pdir / "scenes.json").exists() else [])
            if not targets:
                self._json({"ok": False, "msg": "Chua co du an — hay bam 'Bat dau' truoc."}, 400)
                return
            outs = []
            for k, d in enumerate(targets, 1):
                if not preview_fresh(d):
                    rc = run_cmd(preview_cmd(cfg, d), HERE, "tai")
                    if rc != 0 or not (d / "preview.mp4").is_file():
                        self._json({"ok": False, "msg": f"Khong tao duoc MP4 cho {d.name}."}, 500)
                        return
                base_name = slugify(str(cfg.get("story_title") or pdir.name or cfg.get("draft_name") or "video"), 40)
                nm = f"{base_name}.mp4" if len(targets) == 1 else f"{base_name} - P{k}.mp4"
                outs.append({"name": nm, "path": d / "preview.mp4"})
            if len(outs) == 1:
                o = outs[0]
                urls = [{"name": o["name"], "file": str(o["path"]),
                         "url": "/api/get?" + urlencode({"path": str(o["path"]), "name": o["name"]})}]
            else:
                zpath = pdir / "mp4_tat_ca.zip"
                if zpath.exists():
                    zpath.unlink()
                with zipfile.ZipFile(zpath, "w", zipfile.ZIP_STORED) as z:
                    for o in outs:
                        z.write(o["path"], o["name"])
                zname = slugify(str(cfg.get("story_title") or pdir.name), 40) + "_mp4.zip"
                urls = [{"name": zname, "file": str(zpath),
                         "url": "/api/get?" + urlencode({"path": str(zpath), "name": zname})}]
            log(f"[tai] Xuat {len(outs)} MP4 -> {'1 file zip' if len(outs) > 1 else outs[0]['name']}")
            self._json({"ok": True, "urls": urls, "count": len(outs)})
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
                    a, b = fill_missing_media(d, int(cfg.get("width") or 1080), int(cfg.get("height") or 1920),
                                              do_audio=False, do_image=True)
                    na += a
                    ni += b
                log(f"[tam] Tao media tam: {ni} anh mau -> {pdir} ({len(targets)} phan)")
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
  #btnDownload{background:#2563eb;flex:1.4}
  #btnStop{background:var(--err);flex:1}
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
  ol.stages li{display:flex;flex-wrap:wrap;align-items:center;gap:10px;padding:8px 4px;border-bottom:1px dashed var(--line)}
  ol.stages li:last-child{border-bottom:0}
  .ic{width:20px;text-align:center;font-weight:700}
  .stbar{flex-basis:100%;height:4px;background:#1a2230;border-radius:3px;overflow:hidden;margin:2px 0 0 30px;width:calc(100% - 30px)}
  .stbar i{display:block;height:100%;background:linear-gradient(90deg,#3b82f6,#22d3ee);border-radius:3px;transition:width .4s ease}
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
      <div><label>Thời lượng mỗi video (giây)</label><input type="number" id="parts_seconds" value="60"></div>
      <div><label>Tốc độ đọc (ký tự/giây)</label><input type="number" id="parts_cps" step="0.5" value="14"></div>
    </div>
    <div class="hint"><b>Thời lượng video (ô "Thời lượng mỗi video")</b> dùng cho <b>cả khi không chia phần</b>:
      AI được yêu cầu viết kịch bản đủ dài để video ra cỡ số giây đó (~<b>số giây × tốc độ đọc</b> ký tự, ~số giây ÷ 6 cảnh);
      nếu kịch bản đầu tiên ngắn hơn 70% mục tiêu, tool tự yêu cầu AI <b>viết lại đầy đủ hơn</b> lần nữa và ghi rõ trong log
      khi không đủ nội dung. Đặt <b>0</b> = để AI tự quyết theo truyện.<br>
      <b>Chia nhiều phần:</b> tick ô trên (hoặc nhập Số phần ≥ 1) → mỗi phần 1 video riêng dài cỡ thời lượng đó,
      thư mục <code>part_01</code>, <code>part_02</code>… Sau khi tạo giọng đọc, tool <b>đo lại thời lượng thật</b> và chuyển cảnh
      sang phần sau nếu lệch &gt;20%. Tốc độ đọc thực tế: tiếng Việt ~13–15, tiếng Anh ~15–17 ký tự/giây.</div>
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
      <summary>Vẽ tranh (API tự động / ComfyUI)</summary>
      <div class="inner">
        <div class="switch"><input type="checkbox" id="image_enabled"><span>Bật</span></div>
        <div class="hint" id="imgDetect"></div>
        <label>Nguồn vẽ ảnh</label>
        <select id="image_provider">
          <option value="gemini">Google Imagen (API — Imagen 3.0 đã ngừng với key mới, lỗi 404 sẽ tự thử Gemini image)</option>
          <option value="gemini-image">Gemini image / nano banana (API — dùng chung key Gemini)</option>
          <option value="comfyui">ComfyUI local (workflow SDXL)</option>
          <option value="openai">OpenAI (gpt-image-1 / DALL·E)</option>
        </select>
        <div id="imgProviderNote" class="hint"></div>
        <div id="imgApiBox">
          <label>API key vẽ ảnh (chỉ cần khi nguồn là Google Imagen / Gemini image / OpenAI; để trống = dùng chung key Gemini ở phần LLM)</label>
          <input type="password" id="image_api_key" placeholder="dán API key...">
          <label>Model vẽ ảnh</label>
          <input type="text" id="image_model" placeholder="imagen-3.0-generate-002">
          <label>API Base URL (ít khi cần đổi)</label>
          <input type="text" id="image_api_base" placeholder="https://generativelanguage.googleapis.com/v1beta">
          <label>Số ảnh vẽ song song (1 = tuần tự/an toàn; tăng nếu key đủ hạn mức)</label>
          <input type="number" id="image_concurrency" value="1" min="1" max="8">
          <div class="hint">Chọn <b>Google Imagen</b> để chạy 100% tự động, không cần cài ComfyUI/GPU — chỉ cần API key Gemini
            (<a href="https://aistudio.google.com/apikey" target="_blank">aistudio.google.com/apikey</a>). Ảnh vẽ theo đúng
            <code>prompt</code> từng cảnh do Gemini tạo. Nếu key để trống, tool dùng chung key ở phần LLM.</div>
        </div>
        <div id="imgComfyBox">
          <label>API Base URL (ComfyUI)</label><input type="text" id="image_base_url" placeholder="http://127.0.0.1:8188">
          <label>File workflow (API format)</label><input type="text" id="image_workflow_file" placeholder="D:\\comfy\\workflow_api.json">
          <div class="hint">Xuất từ ComfyUI bằng <b>Save (API Format)</b> — không cần sửa tay: tool tự gắn prompt/seed/tên file
            vào node <code>KSampler</code>, <code>SaveImage</code>, <code>CLIPTextEncode</code>. Nếu muốn chỉ định chỗ khác thì
            dán tay <code>{{PROMPT}}</code>, <code>{{SEED}}</code>, <code>{{PREFIX}}</code> vào ô tương ứng.</div>
          <label>Thư mục ComfyUI (để trống = tự dò ổ C/D/E, Desktop…)</label>
          <input type="text" id="image_comfyui_dir" placeholder="D:\\ComfyUI">
          <div class="hint">Tự động: khi bấm Bắt đầu, nếu ComfyUI chưa chạy mà tìm thấy <code>run_nvidia_gpu.bat</code> trong thư mục này
            thì tool tự mở; nếu chưa có workflow thì tool tự tạo workflow API từ model đang có trong <code>models\\checkpoints</code>
            và tự bật vẽ tranh.</div>
          <label>Seed gốc (0 = giữ nguyên trong workflow)</label><input type="number" id="image_seed" value="0">
        </div>
        <label style="margin-top:12px">Phong cách ảnh (style prompt tiếng Anh — tự nối vào sau prompt mỗi cảnh)</label>
        <textarea id="image_style" style="min-height:70px" placeholder="2D cartoon illustration, thick black ink outlines, ..."></textarea>
        <div class="hint">Áp dụng cho mọi nguồn vẽ (Imagen / Gemini / ComfyUI / OpenAI). Mặc định là phong cách
          truyện tranh nét viền đen, bảng màu tối + điểm vàng (giống video mẫu). Để trống = dùng nguyên prompt cảnh.</div>
      </div>
    </details>

    <div class="btns">
      <button id="btnStart">▶ Bắt đầu</button>
      <button id="btnDownload">⬇ Tải về MP4</button>
      <button id="btnStop" disabled>■ Dừng</button>
    </div>
    <div class="hint">Chọn dữ liệu ở 3 mục trên (Soạn kịch bản / Tạo giọng đọc / Vẽ tranh) → bấm <b>▶ Bắt đầu</b>:
      tool tự phân tích truyện, chia cảnh/phần theo thời lượng bạn đặt rồi dựng xong dự án.
      Xong thì bấm <b>⬇ Tải về MP4</b> để lấy video (1 phần = 1 file .mp4; nhiều phần = 1 file .zip chứa tất cả .mp4).
      <b>■ Dừng</b> để ngừng giữa chừng.</div>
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
const CLIENT_BUILD = "2026-12-31 11:00";
let staleWarned = false;
const LLM = {enabled:"llm_enabled", base_url:"llm_base_url", api_key:"llm_api_key", model:"llm_model", scene_count:"llm_scene_count"};
const TTS = {enabled:"tts_enabled", base_url:"tts_base_url", ref_audio:"tts_ref_audio", prompt_text:"tts_prompt_text", text_lang:"tts_text_lang", prompt_lang:"tts_prompt_lang"};
const IMG = {enabled:"image_enabled", provider:"image_provider", base_url:"image_base_url", workflow_file:"image_workflow_file", seed:"image_seed", api_key:"image_api_key", model:"image_model", api_base:"image_api_base"};
const LABELS = {script:"Soạn kịch bản (LLM)", tts:"Tạo giọng đọc (GPT-SoVITS)", images:"Vẽ tranh (API/ComfyUI)", draft:"Đóng gói draft CapCut"};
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
  $("image_provider").value = cfg.image.provider || "gemini";
  $("image_base_url").value = cfg.image.base_url || "";
  $("image_workflow_file").value = cfg.image.workflow_file || "";
  $("image_seed").value = cfg.image.seed || 0;
  $("image_api_key").value = cfg.image.api_key || "";
  $("image_model").value = cfg.image.model || "";
  $("image_api_base").value = cfg.image.api_base || "";
  $("image_concurrency").value = cfg.image.concurrency || 1;
  $("image_comfyui_dir").value = cfg.image.comfyui_dir || "";
  $("image_style").value = cfg.image.style || "";
  updateImageProvider();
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
  cfg.image = {enabled:$("image_enabled").checked, provider:$("image_provider").value,
               base_url:$("image_base_url").value.trim(),
               workflow_file:$("image_workflow_file").value.trim(), seed:+$("image_seed").value || 0,
               api_key:$("image_api_key").value, model:$("image_model").value.trim(),
               api_base:$("image_api_base").value.trim(), concurrency:+$("image_concurrency").value || 1,
               comfyui_dir:$("image_comfyui_dir").value.trim(),
               style:$("image_style").value.trim()};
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
    const pr = (typeof s.progress === "number") ? Math.max(0, Math.min(1, s.progress)) : 0;
    if ((s.status === "running" || s.status === "done") && pr > 0){
      const bar = document.createElement("div");
      bar.className = "stbar";
      bar.innerHTML = `<i style="width:${Math.round(pr*100)}%"></i>`;
      li.appendChild(bar);
    }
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
    $("btnDownload").disabled = busy || downloading;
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
        if (s.result.parts[0].srt_en){
          h += `<br>Phụ đề tiếng Anh: <code>${s.result.parts[0].srt_en}</code> … mỗi phần 1 file subtitles_en.srt`;
        }
        if (Array.isArray(s.result.rst) && s.result.rst.length){
          h += `<br>Kịch bản đọc kèm thời gian: <code>${s.result.rst.join("</code>, <code>")}</code>`;
        }
        res.innerHTML = h;
      } else {
        res.innerHTML = `✔ Draft: <code>${s.result.output_dir}</code><br>Phụ đề: <code>${s.result.srt || "(khong co)"}</code>`
          + (s.result.srt_en ? `<br>Phụ đề tiếng Anh: <code>${s.result.srt_en}</code>` : "")
          + (Array.isArray(s.result.rst) && s.result.rst.length
              ? `<br>Kịch bản đọc kèm thời gian: <code>${s.result.rst.join("</code>, <code>")}</code>` : "");
      }
    } else res.style.display = "none";
  }catch(e){}
}

const PRESETS = {
  gemini:   {base_url:"https://generativelanguage.googleapis.com/v1beta/openai", model:"gemini-3.5-flash-lite"},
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

// Tự chuyển sang Gemini ngay khi người dùng dán truyện (nếu chưa tự cấu hình nhà cung cấp khác)
function maybeAutoGemini(){
  try{
    if ($("llm_enabled").checked) return;                 // đã bật -> tôn trọng lựa chọn
    if ($("llm_base_url").value.trim() || $("llm_model").value.trim()) return;  // đã cấu hình -> không đổi
    if (!$("story").value.trim()) return;                 // chưa có truyện
    $("llm_base_url").value = PRESETS.gemini.base_url;
    $("llm_model").value = PRESETS.gemini.model;
    $("llm_enabled").checked = true;
    saveNow();
    $("llmDetect").innerHTML = '🤖 Đã tự chọn Gemini khi bạn dán truyện. Có API key thì bấm <b>▶ Bắt đầu</b> để tự tóm tắt; chưa có key thì bấm <b>📋 Copy prompt</b> để dán sang Gemini web.';
  }catch(e){}
}
$("story").addEventListener("paste", () => setTimeout(maybeAutoGemini, 60));
$("story").addEventListener("input", () => setTimeout(maybeAutoGemini, 500));

// Hiện/ẩn ô nhập theo nguồn vẽ ảnh (API vs ComfyUI)
function updateImageProvider(){
  const p = $("image_provider").value;
  const api = (p !== "comfyui");
  const apiBox = $("imgApiBox"), comfyBox = $("imgComfyBox");
  // Luôn hiện cả 2 nhóm, chỉ làm mờ nhóm không dùng để không bị "mất" ô API key
  if (apiBox){ apiBox.style.display = ""; apiBox.style.opacity = api ? "1" : "0.45"; }
  if (comfyBox){ comfyBox.style.display = ""; comfyBox.style.opacity = api ? "0.45" : "1"; }
  const note = $("imgProviderNote");
  if (note) note.innerHTML = api
    ? "Nguồn đang chọn: <b>API</b> → nhập <b>API key vẽ ảnh</b> bên dưới (để trống = dùng chung key Gemini ở phần Soạn kịch bản)."
    : "Nguồn đang chọn: <b>ComfyUI local</b> → KHÔNG cần API key; bỏ qua nhóm ô API (đang làm mờ). Muốn dùng API thì đổi ô Nguồn vẽ ảnh lại.";
}
$("image_provider").addEventListener("change", () => {
  const p = $("image_provider").value;
  const defaults = {gemini:"imagen-3.0-generate-002", "gemini-image":"gemini-2.5-flash-image", openai:"gpt-image-1"};
  const m = $("image_model");
  // đổi model mặc định theo nguồn, trừ khi người dùng đã gõ model riêng
  if (m && (!m.value.trim() || /^(imagen-|gemini-.*image|gpt-image|dall-e)/.test(m.value.trim()))){
    m.value = defaults[p] || m.value;
  }
  updateImageProvider(); saveNow();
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
      $("imgDetect").innerHTML = '<span class="okline">🟢 Phát hiện ComfyUI tại cổng 8188 (nếu chọn nguồn ComfyUI — đã tự bật).</span>';
      if (($("image_provider").value || "comfyui") === "comfyui" && !$("image_enabled").checked){ $("image_enabled").checked = true; saveNow(); }
    }
  }catch(e){}
}

$("btnStart").onclick = start;
$("btnStop").onclick = stop;
$("btnPrompt").onclick = genPrompt;
$("btnPaste").onclick = pasteBook;

let downloading = false;
async function downloadMp4(){
  const b = $("btnDownload");
  const old = b.textContent;
  downloading = true;
  b.disabled = true; b.textContent = "⏳ Đang xuất MP4...";
  $("result").style.display = "block";
  $("result").innerHTML = '<div class="hint">Đang dựng file MP4 (video càng dài càng lâu — xem log bên dưới)...</div>';
  try{
    const r = await fetch("/api/download", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({})});
    const j = await r.json();
    if (!j.ok){
      $("result").innerHTML = '<div style="color:#fca5a5">✖ ' + (j.msg || "Không xuất được MP4") + '</div>';
      return;
    }
    let h = '<div class="okline">✔ Đã xuất MP4:</div>';
    for (const u of j.urls){
      const a = document.createElement("a");
      a.href = u.url; a.download = u.name;
      document.body.appendChild(a); a.click(); a.remove();
      h += '<div>• <a href="' + u.url + '" download="' + u.name + '" style="color:#7dd3fc;text-decoration:underline">' + u.name + '</a></div>';
      if (u.file) h += '<div class="hint">File trên máy: ' + u.file + '</div>';
      await new Promise(res => setTimeout(res, 900));
    }
    h += '<div class="hint">Nếu trình duyệt không tự tải, bấm vào tên file màu xanh ở trên (hoặc mở đường dẫn file trên máy).</div>';
    $("result").innerHTML = h;
  }catch(e){
    $("result").innerHTML = '<div style="color:#fca5a5">✖ Lỗi tải về: ' + e + '</div>';
  }finally{
    downloading = false;
    b.disabled = false; b.textContent = old;
  }
}
$("btnDownload").onclick = downloadMp4;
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
