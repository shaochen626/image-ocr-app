# -*- coding: utf-8 -*-
"""
图片转文字
==========
默认完全离线：本地 RapidOCR 推理，不联网、不上传任何图片。
可选「在线识别」：联网时把图片交给在线 OCR 服务，失败可自动回落到本地。

技术栈：Tkinter + RapidOCR(ONNXRuntime) + Pillow
支持：中英文混合识别、批量图片、剪贴板粘贴、拖拽导入、结果编辑与导出
"""

import os
import io
import re
import sys
import json
import time
import queue
import shutil
import socket
import base64
import tempfile
import threading
import traceback
import webbrowser
import urllib.error
import urllib.parse
import urllib.request

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import numpy as np
from PIL import Image, ImageOps, ImageTk, ImageGrab, ImageDraw, ImageFont

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    _BASE_TK = TkinterDnD.Tk
    _HAS_DND = True
except Exception:  # 无拖拽支持时优雅降级
    _BASE_TK = tk.Tk
    _HAS_DND = False


APP_NAME = "图片转文字"
APP_VERSION = "1.2.0"
GITHUB_URL = "https://github.com/shaochen626"
GITHUB_HANDLE = "shaochen626"
USER_AGENT = f"ImageOCR/{APP_VERSION} (Windows; github.com/shaochen626)"

# 在线识别服务商
DEFAULT_OCRSPACE_KEY = "helloworld"      # 官方公开演示密钥，额度有限
PROVIDERS = {
    "ocrspace": {
        "label": "OCR.space（免费，无需注册）",
        "short": "OCR.space",
        "hint": "内置演示密钥为共享额度、常被限流，建议申请自己的免费 Key。",
        "key_url": "https://ocr.space/ocrapi/freekey",
    },
    "baidu": {
        "label": "百度通用文字识别（需 AK/SK）",
        "short": "百度 OCR",
        "hint": "在百度智能云「文字识别」控制台创建应用后获取。",
        "key_url": "https://console.bce.baidu.com/ai/#/ai/ocr/overview/index",
    },
}
CONFIG_DIR = os.path.join(
    os.environ.get("APPDATA", os.path.expanduser("~")), "ImageOCR"
)
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".gif", ".jfif")
FILE_TYPES = [
    ("图片文件", "*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff *.gif *.jfif"),
    ("所有文件", "*.*"),
]

C = {
    "bg":        "#F4F6F9",
    "card":      "#FFFFFF",
    "border":    "#E4E7EC",
    "primary":   "#2F6FED",
    "primary_d": "#2458C4",
    "primary_l": "#EAF1FE",
    "text":      "#1D2129",
    "muted":     "#6B7280",
    "soft":      "#F5F7FA",
    "green":     "#1F9D63",
    "red":       "#D14343",
    "amber":     "#B26B00",
}

UI_FONT = "Microsoft YaHei UI"
MONO_FONT = "Consolas"


def pick_ui_font(root):
    """目标机器可能没装微软雅黑（英文版系统/精简版），按顺序回退可用字体。"""
    try:
        import tkinter.font as tkfont
        fams = {f.lower() for f in tkfont.families(root)}
        for c in ("Microsoft YaHei UI", "Microsoft YaHei", "微软雅黑",
                  "SimHei", "NSimSun", "Segoe UI", "Tahoma"):
            if c.lower() in fams:
                return c
    except Exception:
        pass
    return "Microsoft YaHei UI"


def res_path(rel):
    """兼容 PyInstaller 打包后的资源路径。"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def human_size(n):
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def short_name(name, limit=20):
    return name if len(name) <= limit else name[: limit - 1] + "…"


def load_bgr(src, high_precision=False):
    """把图片读成 BGR ndarray（RapidOCR 内部按 OpenCV 顺序处理）。"""
    img = Image.open(src) if isinstance(src, str) else src
    try:
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")

        w, h = img.size
        if high_precision:
            short_side = min(w, h)
            if short_side < 1200:
                scale = min(1200 / max(short_side, 1), 3.0)
                img = img.resize(
                    (max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS
                )
        w, h = img.size
        if max(w, h) > 4200:  # 超大图限制，防止内存爆掉
            scale = 4200 / max(w, h)
            img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

        return np.array(img)[:, :, ::-1].copy()
    finally:
        if isinstance(src, str):
            img.close()


_TERMINATOR = re.compile(r"[。！？；：!?;:）)】》”\"'』]$")
_BULLET = re.compile(r"^(?:[•·▪◦\-\*]|[（(]?\d{1,2}[.、)）]|[（(][一二三四五六七八九十]+[)）]|[一二三四五六七八九十]+、)")


def sort_reading_order(items):
    """按「行聚类 + 行内从左到右」重排，修正表格、多列内容的顺序。"""
    if len(items) < 2:
        return items
    items = sorted(items, key=lambda i: i["y"])
    rows = []
    for it in items:
        best = None
        best_ov = 0.0
        for row in rows:
            ry1 = min(x["y"] for x in row)
            ry2 = max(x["y2"] for x in row)
            ov = min(ry2, it["y2"]) - max(ry1, it["y"])
            if ov > 0:
                ratio = ov / max(1.0, min(it["h"] or 1, (ry2 - ry1) or 1))
                if ratio > best_ov:
                    best_ov, best = ratio, row
        if best is not None and best_ov >= 0.5:
            best.append(it)
        else:
            rows.append([it])
    rows.sort(key=lambda r: min(x["y"] for x in r))
    ordered = []
    for row in rows:
        row.sort(key=lambda i: i["x"])
        ordered.extend(row)
    return ordered


def _join_row(row):
    """把同一视觉行里被切开的小片段接回一行；间距过大时仍保留为多行。"""
    heights = sorted(i["h"] for i in row if i["h"] > 0) or [20]
    h = heights[len(heights) // 2] or 20
    lines = []
    cur = None
    for it in row:
        if cur is None:
            cur = {k: it[k] for k in ("t", "x", "y", "y2", "h")}
            cur["x2"] = it["x2"]
            continue
        gap = it["x"] - cur["x2"]
        if gap < 0.7 * h:
            cur["t"] += it["t"]
        elif gap < 2.6 * h:
            sep = " "
            if re.match(r"[\u4e00-\u9fff]", cur["t"][-1:]) and re.match(r"[\u4e00-\u9fff]", it["t"][:1]):
                sep = ""
            cur["t"] += sep + it["t"]
        else:
            lines.append(cur)
            cur = {k: it[k] for k in ("t", "x", "y", "y2", "h")}
            cur["x2"] = it["x2"]
            continue
        cur["x2"] = max(cur["x2"], it["x2"])
        cur["y2"] = max(cur["y2"], it["y2"])
        cur["h"] = max(cur["h"], it["h"])
    if cur:
        lines.append(cur)
    return lines


def compose_text(lines, merge_paragraphs=False):
    """把 OCR 结果拼成文本；可选按坐标把折行合成段落。"""
    if not lines:
        return ""
    items = []
    for line in lines:
        if len(line) < 2:
            continue
        box, text = line[0], (line[1] or "").strip()
        if not text:
            continue
        ys = [float(p[1]) for p in box]
        xs = [float(p[0]) for p in box]
        items.append({"t": text, "x": min(xs), "x2": max(xs),
                      "y": min(ys), "y2": max(ys), "h": max(ys) - min(ys)})
    if not items:
        return ""
    ordered = sort_reading_order(items)
    if not merge_paragraphs:
        return "\n".join(i["t"] for i in ordered)

    # 先按视觉行聚合并接回被切开的片段
    rows, cur_row = [], []
    for it in ordered:
        if cur_row and it["y"] > max(x["y2"] for x in cur_row) - min(x["h"] for x in cur_row) * 0.3:
            rows.append(cur_row)
            cur_row = []
        cur_row.append(it)
    if cur_row:
        rows.append(cur_row)

    lines_out = []
    for row in rows:
        row_lines = _join_row(sorted(row, key=lambda i: i["x"]))
        for ln in row_lines:
            ln["multi"] = len(row_lines) > 1  # 同一行有多个单元格（表格）时不做段落合并
        lines_out.extend(row_lines)

    if not lines_out:
        return ""
    max_w = max(l["x2"] - l["x"] for l in lines_out) or 1
    out = [lines_out[0]["t"]]
    prev = lines_out[0]
    for cur in lines_out[1:]:
        h_ref = ((prev["h"] + cur["h"]) / 2) or 1
        gap = cur["y"] - prev["y2"]
        same_col = abs(cur["x"] - prev["x"]) < max(14.0, h_ref * 1.4)
        size_ok = 0.66 < (cur["h"] / (prev["h"] or 1)) < 1.5
        prev_w = prev["x2"] - prev["x"]
        full_line = prev_w >= max_w * 0.55
        can_merge = (
            -h_ref * 0.3 < gap < h_ref * 1.1
            and same_col and size_ok and full_line
            and not prev.get("multi") and not cur.get("multi")
            and not _TERMINATOR.search(prev["t"])
            and not _BULLET.match(cur["t"])
        )
        if can_merge:
            joiner = ""
            if re.search(r"[A-Za-z0-9,]$", prev["t"]) and re.match(r"^[A-Za-z0-9]", cur["t"]):
                joiner = " "
            out[-1] = out[-1] + joiner + cur["t"]
            prev = {**cur, "t": out[-1], "x2": max(prev["x2"], cur["x2"])}
        else:
            out.append(cur["t"])
            prev = cur
    return "\n".join(out)


# ---------------------------------------------------------------- 运行环境适配
def _prepare_ocr_runtime():
    """RapidOCR 用 importlib 按顶层模块名（ch_ppocr_v3_det 等）动态加载子包，
    打包成 exe 后这些名字不在 sys.modules 里，需要手工建立别名。"""
    import importlib

    try:
        import rapidocr_onnxruntime  # noqa: F401
    except Exception:
        return
    for name in ("utils", "ch_ppocr_v3_det", "ch_ppocr_v3_det.utils",
                 "ch_ppocr_v3_rec", "ch_ppocr_v3_rec.utils",
                 "ch_ppocr_v2_cls", "ch_ppocr_v2_cls.utils"):
        try:
            sys.modules[name] = importlib.import_module("rapidocr_onnxruntime." + name)
        except Exception:
            sys.modules.pop(name, None)


# ---------------------------------------------------------------- 在线识别
class OnlineError(Exception):
    """在线识别失败，消息可直接展示给用户。"""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _normalize(text):
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = "\n".join(line.rstrip() for line in s.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def _brief(text, limit=160):
    s = re.sub(r"<[^>]+>", " ", str(text or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit] + ("…" if len(s) > limit else "")


def _post(url, body, headers=None, timeout=50, retries=1):
    """POST 二进制体；遇到限流/网关错误按退避重试，其余错误直接转成可读消息。"""
    for attempt in range(retries + 1):
        try:
            return _post_once(url, body, headers, timeout)
        except OnlineError as exc:
            retryable = exc.status in (429, 500, 502, 503, 504)
            if attempt < retries and retryable:
                time.sleep(2.5)
                continue
            raise


def _post_once(url, body, headers=None, timeout=50):
    hdrs = {"User-Agent": USER_AGENT}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=body, method="POST", headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = _brief(exc.read().decode("utf-8", "replace"))
        except Exception:
            pass
        tail = f"：{detail}" if detail else ""
        low = detail.lower()
        if ("api key not valid" in low or "invalid api key" in low
                or "e555" in low or "e101" in low):
            raise OnlineError("API Key 无效，请更换密钥或清空以使用内置演示密钥", exc.code)
        if exc.code == 429:
            raise OnlineError("请求过于频繁或免费额度已用尽（HTTP 429）：可在设置里换用自己的 Key，或切回本地识别", exc.code)
        if exc.code in (401, 403):
            raise OnlineError(f"密钥无效或无调用权限（HTTP {exc.code}）{tail}", exc.code)
        raise OnlineError(f"服务返回 HTTP {exc.code}{tail}", exc.code)
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise OnlineError("连接超时，请检查网络或代理设置")
        raise OnlineError(f"无法连接服务器：{_brief(reason)}")
    except (socket.timeout, TimeoutError):
        raise OnlineError("连接超时，请检查网络或代理设置")
    except OSError as exc:
        raise OnlineError(f"网络异常：{_brief(exc)}")


def image_to_jpeg(img, max_side=2000, budget=900 * 1024):
    """压到服务商能接受的体积：先限长边，再逐级降质，仍超标则缩小尺寸。"""
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")

    if max(img.size) > max_side:
        k = max_side / max(img.size)
        img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))),
                         Image.LANCZOS)
    data = b""
    for _ in range(4):
        for quality in (88, 78, 68, 56):
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=quality, optimize=True)
            data = buf.getvalue()
            if len(data) <= budget:
                return data
        img = img.resize((max(1, int(img.width * 0.8)), max(1, int(img.height * 0.8))),
                         Image.LANCZOS)
    return data


def _upload_jpeg(path, max_side=2000, budget=900 * 1024, high_precision=False):
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            im.load()
            img = im.copy()
    except Exception as exc:
        raise OnlineError(f"无法读取图片：{exc}")
    if high_precision:
        w, h = img.size
        if min(w, h) < 1000:
            k = min(2.0, 1000 / max(min(w, h), 1))
            img = img.resize((int(w * k), int(h * k)), Image.LANCZOS)
    return image_to_jpeg(img, max_side, budget)


# 演示密钥会在结果首行插入广告式提示，需要剔除
_SERVICE_NOTE = re.compile(r"^\[?\s*note:.*(ocr\.space|demo key|testing only).*$", re.I)


def _strip_service_notes(text):
    keep = [l for l in str(text or "").split("\n") if not _SERVICE_NOTE.match(l.strip())]
    return _normalize("\n".join(keep))


def ocrspace_ocr(jpeg, key):
    """OCR.space：multipart 上传，返回按行组织的纯文本。"""
    key = (key or "").strip() or DEFAULT_OCRSPACE_KEY
    boundary = "----ImageOCR" + str(int(time.time() * 1000))

    def field(name, value):
        return (f"--{boundary}\r\nContent-Disposition: form-data; "
                f"name=\"{name}\"\r\n\r\n{value}\r\n").encode("utf-8")

    body = b"".join([
        field("apikey", key),
        field("language", "chs"),
        field("isOverlayRequired", "false"),
        field("OCREngine", "2"),
        field("scale", "true"),
        (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
         f"filename=\"image.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n").encode("utf-8"),
        jpeg,
        b"\r\n",
        f"--{boundary}--\r\n".encode("utf-8"),
    ])
    raw = _post("https://api.ocr.space/parse/image", body,
                {"Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=60)
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        raise OnlineError("服务返回了无法解析的内容，请稍后再试")

    if data.get("IsErroredOnProcessing"):
        msg = data.get("ErrorMessage") or data.get("ErrorDetails") or "服务处理失败"
        if isinstance(msg, (list, tuple)):
            msg = "；".join(str(m) for m in msg)
        msg = _brief(msg, 200)
        low = msg.lower()
        if "invalid api key" in low or "e101" in low:
            raise OnlineError("API Key 无效，请更换密钥或清空以使用内置演示密钥")
        if "limit" in low or "quota" in low or "e500" in low:
            raise OnlineError(f"超出免费额度或文件过大：{msg}")
        raise OnlineError(f"在线服务处理失败：{msg}")

    pieces = [str(p.get("ParsedText") or "")
              for p in (data.get("ParsedResults") or []) if isinstance(p, dict)]
    text = _strip_service_notes("\n".join(pieces))
    if not text:
        raise OnlineError("在线服务没有识别到文字")
    return text


_TOKEN_CACHE = {}
_TOKEN_LOCK = threading.Lock()


def baidu_token(ak, sk, force=False):
    now = time.time()
    with _TOKEN_LOCK:
        hit = _TOKEN_CACHE.get(ak)
        if hit and not force and hit[1] > now:
            return hit[0]
    qs = urllib.parse.urlencode({
        "grant_type": "client_credentials", "client_id": ak, "client_secret": sk,
    })
    raw = _post("https://aip.baidubce.com/oauth/2.0/token?" + qs, b"", timeout=30)
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        raise OnlineError("百度鉴权返回无法解析的内容")
    token = data.get("access_token")
    if not token:
        msg = data.get("error_description") or data.get("error") or "未知错误"
        raise OnlineError(f"百度鉴权失败：{_brief(msg)}（请检查 AK / SK）")
    with _TOKEN_LOCK:
        _TOKEN_CACHE[ak] = (token, now + max(60, int(data.get("expires_in", 2592000)) - 300))
    return token


def baidu_ocr(jpeg, ak, sk, retry=True):
    """百度通用文字识别：base64 表单上传，按行返回。"""
    token = baidu_token(ak, sk)
    body = urllib.parse.urlencode({
        "image": base64.b64encode(jpeg).decode("ascii"),
        "language_type": "CHN_ENG",
        "detect_direction": "true",
        "detect_language": "true",
        "paragraph": "false",
        "probability": "false",
    }).encode("utf-8")
    url = ("https://aip.baidubce.com/rest/2.0/ocr/v1/general_basic?access_token="
           + urllib.parse.quote(token, safe=""))
    raw = _post(url, body, {"Content-Type": "application/x-www-form-urlencoded"}, timeout=45)
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        raise OnlineError("百度 OCR 返回无法解析的内容")

    code = data.get("error_code")
    if code is not None:
        try:
            code = int(code)
        except Exception:
            code = -1
        if code in (110, 111) and retry:          # 令牌失效，重取一次
            baidu_token(ak, sk, force=True)
            return baidu_ocr(jpeg, ak, sk, retry=False)
        hint = {17: "今日免费额度已用完", 18: "请求过于频繁（QPS 超限）",
                19: "请求总量超出限额", 100: "参数错误", 6: "无权限调用该接口"}.get(code, "")
        tail = f"（{hint}）" if hint else f"（{code}）"
        raise OnlineError(f"百度 OCR 出错：{_brief(data.get('error_msg'))}{tail}")

    lines = [str(w.get("words") or "").strip()
             for w in (data.get("words_result") or []) if isinstance(w, dict)]
    text = _normalize("\n".join(l for l in lines if l))
    if not text:
        raise OnlineError("在线服务没有识别到文字")
    return text


def online_recognize(path, opt, high_precision=False):
    """按配置调用在线服务，返回纯文本。"""
    provider = opt.get("provider") or "ocrspace"
    if provider == "baidu":
        ak = (opt.get("baidu_ak") or "").strip()
        sk = (opt.get("baidu_sk") or "").strip()
        if not ak or not sk:
            raise OnlineError("尚未填写百度 AK / SK，请到「设置 → 识别引擎」中完善")
        jpeg = _upload_jpeg(path, max_side=3000, budget=1400 * 1024,
                            high_precision=high_precision)
        return baidu_ocr(jpeg, ak, sk)

    jpeg = _upload_jpeg(path, max_side=2000, budget=900 * 1024,
                        high_precision=high_precision)
    return ocrspace_ocr(jpeg, opt.get("ocrspace_key") or DEFAULT_OCRSPACE_KEY)


def online_selftest(opt):
    """现场生成一张小图，走完整链路验证连通与密钥。"""
    img = Image.new("RGB", (520, 180), "white")
    draw = ImageDraw.Draw(img)
    font = None
    for name in ("arial.ttf", "segoeui.ttf"):
        try:
            font = ImageFont.truetype(name, 52)
            break
        except Exception:
            continue
    draw.text((34, 58), "ONLINE 12345", font=font or ImageFont.load_default(),
              fill="#111111")
    jpeg = image_to_jpeg(img, max_side=520, budget=200 * 1024)

    provider = opt.get("provider") or "ocrspace"
    if provider == "baidu":
        ak = (opt.get("baidu_ak") or "").strip()
        sk = (opt.get("baidu_sk") or "").strip()
        if not ak or not sk:
            raise OnlineError("请先填写百度 AK 与 SK")
        text = baidu_ocr(jpeg, ak, sk)
    else:
        text = ocrspace_ocr(jpeg, opt.get("ocrspace_key") or DEFAULT_OCRSPACE_KEY)

    snippet = re.sub(r"\s+", " ", text).strip()[:36]
    if "12345" not in text.replace(" ", ""):
        return f"已连通，但返回内容异常：{snippet}"
    return f"连接正常 · 识别返回：{snippet}"


def merge_plain_text(text):
    """在线服务只给纯文本，没有坐标。以「接近最长行 + 不以终止符结尾」判断折行，
    阈值取得偏严：宁可少合并，也不要把相邻的独立行粘在一起。"""
    lines = [l.strip() for l in str(text or "").split("\n")]
    widths = [len(l) for l in lines if l]
    if len(widths) < 3:
        return text
    ref = max(widths)
    if ref < 12:
        return text
    floor = max(14, int(ref * 0.92))
    out = []
    for line in lines:
        if not line:
            out.append("")
            continue
        if out and out[-1]:
            prev = out[-1]
            key_value = ("：" in prev[:5]) or (":" in prev[:5])
            if (len(prev) >= floor
                    and not key_value
                    and not _TERMINATOR.search(prev)
                    and not _BULLET.match(line)
                    and len(line) >= int(ref * 0.6)
                    and not line.startswith(("【", "[", "（", "("))):
                out[-1] = prev + line
                continue
        out.append(line)
    return "\n".join(out)


# ---------------------------------------------------------------- 识别线程
class OcrWorker(threading.Thread):
    def __init__(self, app, engine, jobs, opts):
        super().__init__(daemon=True)
        self.app = app
        self.engine = engine
        self.jobs = jobs
        self.opts = opts
        self.high_precision = bool(opts.get("high_precision"))
        self.merge_paragraphs = bool(opts.get("merge_paragraphs"))
        self.online = opts.get("online")        # None 或服务配置
        self.fallback = bool(opts.get("fallback"))
        self.online_dead = False

    def _local_text(self, job):
        if self.engine is None:
            self.engine = self.app._get_engine(False)
        arr = load_bgr(job["path"], self.high_precision)
        result, _ = self.engine(arr)
        return compose_text(result or [], self.merge_paragraphs)

    def _one(self, job):
        """返回识别文本：在线优先（可回落），否则纯本地。"""
        q = self.app.q
        if self.online and not self.online_dead:
            try:
                text = online_recognize(job["path"], self.online, self.high_precision)
                return merge_plain_text(text) if self.merge_paragraphs else text
            except OnlineError as exc:
                if not self.fallback:
                    raise
                q.put(("note", f"在线识别失败（{exc}），本次剩余图片改用本地识别"))
            except Exception as exc:
                if not self.fallback:
                    raise OnlineError(f"在线识别异常：{exc}")
                q.put(("note", f"在线识别异常（{exc}），本次剩余图片改用本地识别"))
            self.online_dead = True
            q.put(("fallback", None))
        return self._local_text(job)

    def run(self):
        q = self.app.q
        total = len(self.jobs)
        try:
            for idx, job in enumerate(self.jobs):
                q.put(("status", f"正在识别 {idx + 1}/{total} · {job['name']}"))
                t0 = time.time()
                try:
                    text = self._one(job)
                    q.put(("part", job["name"], text, time.time() - t0))
                    if self.online and not self.online_dead and idx + 1 < total:
                        time.sleep(0.8)      # 在线服务多有 QPS 限制，逐张之间留间隔
                except OnlineError as exc:
                    q.put(("part", job["name"], f"[在线识别失败] {exc}", 0.0))
                except Exception as exc:      # 单张失败不影响其余
                    q.put(("part", job["name"], f"[识别失败] {exc}", 0.0))
                q.put(("progress", int((idx + 1) / total * 100)))
            q.put(("done", None))
        except Exception:
            q.put(("error", traceback.format_exc(limit=3)))


# ---------------------------------------------------------------- 主界面
class App(_BASE_TK):
    def __init__(self):
        super().__init__()
        self.cfg = self._load_cfg()

        # 识别方式：local 本地离线 / online 在线服务
        self.engine_mode = self.cfg.get("engine_mode", "local")
        if self.engine_mode not in ("local", "online"):
            self.engine_mode = "local"
        self.online_opt = {
            "provider": self.cfg.get("online_provider", "ocrspace"),
            "ocrspace_key": self.cfg.get("ocrspace_key", ""),
            "baidu_ak": self.cfg.get("baidu_ak", ""),
            "baidu_sk": self.cfg.get("baidu_sk", ""),
        }
        if self.online_opt["provider"] not in PROVIDERS:
            self.online_opt["provider"] = "ocrspace"

        self.title(f"{APP_NAME} v{APP_VERSION}")
        try:
            self.iconbitmap(res_path(os.path.join("assets", "app.ico")))
        except Exception:
            pass

        self.images = []        # [{"path","name","size","temp"}]
        self.q = queue.Queue()
        self.engine = None
        self.engine_high = None
        self._engine_ok = None
        self._engine_lock = threading.Lock()
        self.busy = False
        self.tempdir = tempfile.mkdtemp(prefix="imgocr_")
        self.blocks = []        # [(name, text, cost)]
        self._preview_src = None
        self._tk_img = None
        self._zoom = 1.0
        self._off = [0, 0]
        self._drag = None
        self._render_job = None
        self._settings_win = None
        self._settings_test_lbl = None
        self._settings_refit = None

        # 识别选项（在「设置」中调整）
        self.var_high = tk.BooleanVar(value=bool(self.cfg.get("high_precision", False)))
        self.var_merge = tk.BooleanVar(value=bool(self.cfg.get("merge_paragraphs", False)))
        self.var_fallback = tk.BooleanVar(value=bool(self.cfg.get("online_fallback", True)))

        global UI_FONT
        UI_FONT = pick_ui_font(self)
        self._setup_style()
        self._build_ui()
        self._bind_keys()
        self._restore_geometry()
        self._refresh_mode_ui()

        if _HAS_DND:
            try:
                self.drop_target_register(DND_FILES)
                self.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._closing = False
        self._poll_job = self.after(80, self._poll_queue)
        self.after(150, self._load_engine_bg)
        self._update_action_state()

        # 支持把图片拖到 exe 图标上 / 用「打开方式」直接传入文件
        cli = [a for a in sys.argv[1:] if os.path.exists(a)]
        if cli:
            self.after(300, lambda: self._add_paths(cli))

    # ------------------------------------------------------------ 配置
    def _load_cfg(self):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_cfg(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            self.cfg.update({
                "geometry": self.geometry(),
                "high_precision": self.var_high.get(),
                "merge_paragraphs": self.var_merge.get(),
                "engine_mode": self.engine_mode,
                "online_provider": self.online_opt["provider"],
                "ocrspace_key": self.online_opt["ocrspace_key"],
                "baidu_ak": self.online_opt["baidu_ak"],
                "baidu_sk": self.online_opt["baidu_sk"],
                "online_fallback": self.var_fallback.get(),
            })
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _work_area(self):
        """可用工作区（不含任务栏），用于窗口不越界。"""
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        try:
            mw, mh = self.wm_maxsize()
            sw, sh = min(sw, mw), min(sh, mh)
        except Exception:
            pass
        return sw, sh

    def _restore_geometry(self):
        geo = self.cfg.get("geometry")
        self.geometry("1200x760")
        self.minsize(940, 620)
        if geo:
            try:
                m = re.match(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", geo)
                if m:
                    w, h, x, y = (int(g) for g in m.groups())
                    aw, ah = self._work_area()
                    w, h = min(w, aw - 20), min(h, ah - 20)
                    w, h = max(w, 940), max(h, 620)
                    x = max(0, min(x, aw - w))
                    y = max(0, min(y, ah - h))
                    self.geometry(f"{w}x{h}+{x}+{y}")
                    # 窗口未映射时 wm_maxsize 可能还返回整屏高度，映射后再校正一次
                    self.after(60, self._clamp_to_work_area)
                    return
            except Exception:
                pass
        self._center(1200, 760)
        self.after(60, self._clamp_to_work_area)

    def _clamp_to_work_area(self):
        try:
            aw, ah = self._work_area()
            w, h = self.winfo_width(), self.winfo_height()
            x, y = self.winfo_x(), self.winfo_y()
            # winfo_y 是窗口外框位置，winfo_rooty 是客户区位置，差值即标题栏高度
            deco = max(0, self.winfo_rooty() - y)
            deco_x = max(0, self.winfo_rootx() - x)
            nx = max(0, min(x, aw - w - deco_x))
            ny = max(0, min(y, ah - h - deco))
            if (nx, ny) != (x, y):
                self.geometry(f"{w}x{h}+{nx}+{ny}")
        except Exception:
            pass

    def _center(self, w, h):
        aw, ah = self._work_area()
        w, h = min(w, aw - 20), min(h, ah - 20)
        self.geometry(f"{w}x{h}+{max(0, (aw - w) // 2)}+{max(0, (ah - h) // 2)}")

    # ------------------------------------------------------------ 样式
    def _setup_style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except Exception:
            pass

        st.configure("TButton", font=(UI_FONT, 10), padding=(12, 7),
                     relief="flat", borderwidth=0, background=C["card"],
                     foreground=C["text"], focuscolor=C["card"])
        st.map("TButton",
               background=[("active", C["soft"]), ("pressed", C["soft"])],
               foreground=[("disabled", "#B4B9C2")])

        st.configure("Primary.TButton", font=(UI_FONT, 10, "bold"), padding=(18, 8),
                     background=C["primary"], foreground="#FFFFFF",
                     borderwidth=0, focuscolor=C["primary"])
        st.map("Primary.TButton",
               background=[("active", C["primary_d"]), ("pressed", C["primary_d"]),
                           ("disabled", "#A9C1F5")],
               foreground=[("disabled", "#F0F4FF")])

        st.configure("Ghost.TButton", font=(UI_FONT, 9), padding=(10, 6),
                     background=C["soft"], foreground=C["text"], borderwidth=0,
                     focuscolor=C["soft"])
        st.map("Ghost.TButton",
               background=[("active", "#E9EDF3"), ("pressed", "#E9EDF3")],
               foreground=[("disabled", "#B4B9C2")])

        st.configure("Mini.TButton", font=(UI_FONT, 9, "bold"), padding=(6, 2),
                     background=C["soft"], foreground=C["muted"], borderwidth=0,
                     focuscolor=C["soft"])
        st.map("Mini.TButton", background=[("active", "#E4E9F2")])

        st.configure("TCheckbutton", font=(UI_FONT, 9), background=C["card"],
                     foreground=C["muted"], focuscolor=C["card"])
        st.map("TCheckbutton",
               background=[("active", C["card"])],
               indicatorcolor=[("selected", C["primary"]), ("!selected", "#FFFFFF")])

        st.configure("OCR.Horizontal.TProgressbar", troughcolor=C["soft"],
                     background=C["primary"], borderwidth=0, thickness=6)
        st.configure("Vertical.TScrollbar", background="#E6EAF0", troughcolor=C["card"],
                     bordercolor=C["card"], lightcolor="#E6EAF0", darkcolor="#E6EAF0",
                     arrowcolor="#9AA3B0", borderwidth=0, arrowsize=11, width=11)
        st.map("Vertical.TScrollbar", background=[("active", "#D5DBE5")])

    def _round_rect(self, canvas, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r,
               x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
               x1, y1 + r, x1, y1]
        return canvas.create_polygon(pts, smooth=True, **kw)

    # ------------------------------------------------------------ 界面
    def _build_ui(self):
        self.configure(bg=C["bg"])
        self._build_header()

        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=12, pady=(10, 6))
        body.columnconfigure(0, minsize=236)
        body.columnconfigure(1, weight=5, minsize=300)
        body.columnconfigure(2, weight=6, minsize=340)
        body.rowconfigure(0, weight=1)

        self._build_files_card(body)
        self._build_preview_card(body)
        self._build_result_card(body)
        self._build_statusbar()

    def _build_header(self):
        hdr = tk.Frame(self, bg=C["card"], height=78)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Frame(self, bg=C["border"], height=1).pack(fill="x")

        logo = tk.Canvas(hdr, width=36, height=36, bg=C["card"],
                         highlightthickness=0)
        logo.pack(side="left", padx=(18, 12))
        self._round_rect(logo, 1, 1, 35, 35, 10, fill=C["primary"], outline="")
        logo.create_text(18, 18, text="字", fill="#FFFFFF",
                         font=(UI_FONT, 15, "bold"))

        box = tk.Frame(hdr, bg=C["card"])
        box.pack(side="left")
        tk.Label(box, text="图片转文字", bg=C["card"], fg=C["text"],
                 font=(UI_FONT, 14, "bold")).pack(anchor="w")
        self.lbl_sub = tk.Label(box, text="本地识别 · 无需联网 · 图片不外传", bg=C["card"],
                                fg=C["muted"], font=(UI_FONT, 9))
        self.lbl_sub.pack(anchor="w", pady=(1, 0))

        right = tk.Frame(hdr, bg=C["card"])
        right.pack(side="right", padx=(0, 18))
        self.btn_run = ttk.Button(right, text="开始识别  F5", style="Primary.TButton",
                                   command=self.start_ocr)
        self.btn_run.pack(side="right")

    def _card(self, parent, col):
        outer = tk.Frame(parent, bg=C["border"])
        outer.grid(row=0, column=col, sticky="nsew",
                   padx=(0 if col == 0 else 10, 0))
        inner = tk.Frame(outer, bg=C["card"])
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        return inner

    def _card_head(self, parent, title):
        head = tk.Frame(parent, bg=C["card"])
        head.pack(fill="x", padx=14, pady=(11, 8))
        tk.Label(head, text=title, bg=C["card"], fg=C["text"],
                 font=(UI_FONT, 10, "bold")).pack(side="left")
        return head

    # -------- 左侧：图片列表
    def _build_files_card(self, parent):
        card = self._card(parent, 0)
        head = self._card_head(card, "图片列表")
        self.lbl_count = tk.Label(head, text="0", bg=C["primary_l"], fg=C["primary"],
                                   font=(UI_FONT, 9, "bold"), padx=7, pady=1)
        self.lbl_count.pack(side="right")

        wrap = tk.Frame(card, bg=C["card"])
        wrap.pack(fill="both", expand=True, padx=(8, 6))
        self.listbox = tk.Listbox(
            wrap, bg=C["card"], fg=C["text"], font=(UI_FONT, 10),
            selectmode="extended", activestyle="none", relief="flat",
            highlightthickness=0, borderwidth=0, exportselection=False,
            width=1,
            selectbackground=C["primary_l"], selectforeground=C["primary"],
        )
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.listbox.yview,
                           style="Vertical.TScrollbar")
        self.listbox.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.listbox.pack(side="left", fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", lambda e: self._show_selected_preview())
        self.listbox.bind("<Delete>", lambda e: self.remove_selected())
        self.listbox.bind("<Button-3>", self._file_menu)

        btns = tk.Frame(card, bg=C["card"])
        btns.pack(fill="x", padx=12, pady=10)
        btns.columnconfigure((0, 1), weight=1, uniform="b")

        self.btn_add = ttk.Button(btns, text="＋ 添加图片", style="Ghost.TButton",
                                   command=self.add_images)
        self.btn_add.grid(row=0, column=0, sticky="ew", pady=(0, 6), padx=(0, 3))
        self.btn_paste = ttk.Button(btns, text="粘贴图片", style="Ghost.TButton",
                                     command=self.paste_clipboard)
        self.btn_paste.grid(row=0, column=1, sticky="ew", pady=(0, 6), padx=(3, 0))

        self.btn_del = ttk.Button(btns, text="移除选中", style="Ghost.TButton",
                                   command=self.remove_selected)
        self.btn_del.grid(row=1, column=0, sticky="ew", padx=(0, 3))
        self.btn_clear = ttk.Button(btns, text="清空", style="Ghost.TButton",
                                     command=self.clear_images)
        self.btn_clear.grid(row=1, column=1, sticky="ew", padx=(3, 0))

    # -------- 中间：预览
    def _build_preview_card(self, parent):
        card = self._card(parent, 1)
        head = self._card_head(card, "预览")
        for text, cmd in (("＋", lambda: self.zoom_preview(1.25)),
                          ("－", lambda: self.zoom_preview(0.8)),
                          ("适应", self.fit_preview)):
            b = ttk.Button(head, text=text, style="Mini.TButton", width=3, command=cmd)
            b.pack(side="right", padx=(4, 0))

        holder = tk.Frame(card, bg=C["soft"])
        holder.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.canvas = tk.Canvas(holder, bg=C["soft"], highlightthickness=0,
                                width=1, height=1)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind("<Control-MouseWheel>", self._on_wheel)
        self.canvas.bind("<ButtonPress-1>", self._on_pan_start)
        self.canvas.bind("<B1-Motion>", self._on_pan_move)
        self.canvas.bind("<Double-Button-1>", lambda e: self.fit_preview())

        self.lbl_meta = tk.Label(card, text="尚未选择图片", bg=C["card"], fg=C["muted"],
                                  font=(UI_FONT, 9), anchor="w")
        self.lbl_meta.pack(fill="x", padx=14, pady=(0, 10))

    # -------- 右侧：结果
    def _build_result_card(self, parent):
        card = self._card(parent, 2)
        head = self._card_head(card, "识别结果")
        self.lbl_words = tk.Label(head, text="0 字", bg=C["card"], fg=C["muted"],
                                   font=(UI_FONT, 9))
        self.lbl_words.pack(side="right")

        wrap = tk.Frame(card, bg=C["card"])
        wrap.pack(fill="both", expand=True, padx=(12, 6))
        self.text = tk.Text(wrap, bg=C["card"], fg=C["text"], wrap="word",
                            relief="flat", highlightthickness=0, borderwidth=0,
                            font=(UI_FONT, 10), undo=True, padx=6, pady=4,
                            width=1, height=6,
                            spacing1=2, spacing3=2, insertbackground=C["text"],
                            selectbackground=C["primary_l"], selectforeground=C["text"])
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.text.yview,
                           style="Vertical.TScrollbar")
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.text.bind("<<Modified>>", self._on_text_modified)
        self.text.bind("<Button-3>", self._text_menu)

        btns = tk.Frame(card, bg=C["card"])
        btns.pack(fill="x", padx=12, pady=10)
        btns.columnconfigure((0, 1, 2), weight=1, uniform="c")
        self.btn_copy = ttk.Button(btns, text="复制全部", style="Ghost.TButton",
                                    command=self.copy_result)
        self.btn_copy.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.btn_save = ttk.Button(btns, text="另存为 TXT", style="Ghost.TButton",
                                    command=self.save_result)
        self.btn_save.grid(row=0, column=1, sticky="ew", padx=4)
        self.btn_clr = ttk.Button(btns, text="清空结果", style="Ghost.TButton",
                                   command=self.clear_result)
        self.btn_clr.grid(row=0, column=2, sticky="ew", padx=(4, 0))

    def _build_statusbar(self):
        bar = tk.Frame(self, bg=C["bg"], height=36)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)

        self.btn_settings = ttk.Button(bar, text="⚙  设置", style="Ghost.TButton",
                                        command=self.open_settings)
        self.btn_settings.pack(side="left", padx=(10, 8), pady=4)

        self.lbl_status = tk.Label(bar, text="就绪 · 拖入图片或点击「添加图片」", bg=C["bg"],
                                    fg=C["muted"], font=(UI_FONT, 9), anchor="w")
        self.lbl_status.pack(side="left", padx=(0, 14))

        self.lbl_engine = tk.Label(bar, text="● 引擎加载中", bg=C["bg"], fg=C["muted"],
                                    font=(UI_FONT, 9))
        self.lbl_engine.pack(side="right", padx=14)
        self.progress = ttk.Progressbar(bar, style="OCR.Horizontal.TProgressbar",
                                         length=150, maximum=100)
        self.progress.pack(side="right", padx=8, pady=13)

    # ------------------------------------------------------------ 快捷键 / 菜单
    def _bind_keys(self):
        self.bind("<F5>", lambda e: self.start_ocr())
        self.bind("<Control-o>", lambda e: self.add_images())
        self.bind("<Control-s>", lambda e: self.save_result())
        self.bind("<Control-v>", self._on_ctrl_v)
        self.bind("<Control-a>", self._on_ctrl_a)
        self.bind("<Control-comma>", lambda e: self.open_settings())

    def _on_ctrl_v(self, event):
        if isinstance(event.widget, tk.Text):
            return None  # 文本框内保留原生粘贴
        self.paste_clipboard()
        return "break"

    def _on_ctrl_a(self, event):
        if isinstance(event.widget, tk.Text):
            return None
        self.listbox.selection_set(0, "end")
        self._show_selected_preview()
        return "break"

    def _file_menu(self, event):
        if not self.images:
            return
        m = tk.Menu(self, tearoff=0, font=(UI_FONT, 9))
        m.add_command(label="移除选中", command=self.remove_selected)
        m.add_command(label="清空列表", command=self.clear_images)
        m.tk_popup(event.x_root, event.y_root)

    def _text_menu(self, event):
        m = tk.Menu(self, tearoff=0, font=(UI_FONT, 9))
        m.add_command(label="复制", command=lambda: self.text.event_generate("<<Copy>>"))
        m.add_command(label="粘贴", command=lambda: self.text.event_generate("<<Paste>>"))
        m.add_separator()
        m.add_command(label="全选", command=lambda: self.text.tag_add("sel", "1.0", "end"))
        m.add_command(label="清空结果", command=self.clear_result)
        m.tk_popup(event.x_root, event.y_root)

    # ------------------------------------------------------------ 图像管理
    def add_images(self):
        init = self.cfg.get("last_dir") or os.path.expanduser("~")
        paths = filedialog.askopenfilenames(
            title="选择图片", initialdir=init, filetypes=FILE_TYPES, parent=self)
        if paths:
            self.cfg["last_dir"] = os.path.dirname(paths[0])
            self._add_paths(list(paths))

    def _add_paths(self, paths, select_last=True):
        added = 0
        skipped = 0
        for p in paths:
            p = os.path.abspath(p)
            if os.path.isdir(p):
                for f in sorted(os.listdir(p)):
                    fp = os.path.join(p, f)
                    if f.lower().endswith(IMAGE_EXTS):
                        added += self._append_image(fp)
                continue
            if not p.lower().endswith(IMAGE_EXTS) or not os.path.isfile(p):
                skipped += 1
                continue
            added += self._append_image(p)
        if added:
            self._refresh_list(select_last)
            self._update_action_state()
            self._set_status(f"已添加 {added} 张图片"
                             + (f"，忽略 {skipped} 个文件" if skipped else ""))
        elif skipped:
            messagebox.showwarning("不支持的格式", "请选择 PNG / JPG / BMP / WEBP / TIFF 等图片文件。",
                                   parent=self)

    def _append_image(self, path):
        if any(os.path.normcase(i["path"]) == os.path.normcase(path) for i in self.images):
            return 0
        try:
            with Image.open(path) as im:
                size = im.size
        except Exception:
            return 0
        self.images.append({
            "path": path,
            "name": os.path.basename(path),
            "size": size,
            "temp": False,
        })
        return 1

    def _refresh_list(self, select_last=True):
        self.listbox.delete(0, "end")
        for i, item in enumerate(self.images, 1):
            self.listbox.insert("end", f" {i:02d}   {short_name(item['name'], 18)}")
        self.lbl_count.configure(text=str(len(self.images)))
        if select_last and self.images:
            idx = len(self.images) - 1
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(idx)
            self.listbox.see(idx)
            self._show_selected_preview()

    def _selected_indexes(self):
        return list(self.listbox.curselection())

    def remove_selected(self):
        idxs = self._selected_indexes()
        if not idxs:
            return
        for idx in reversed(idxs):
            item = self.images.pop(idx)
            if item.get("temp"):
                try:
                    os.remove(item["path"])
                except Exception:
                    pass
        self._refresh_list(select_last=False)
        if self.images:
            self.listbox.selection_set(min(idxs[0], len(self.images) - 1))
            self._show_selected_preview()
        else:
            self._clear_preview()
        self._update_action_state()
        self._set_status(f"已移除 {len(idxs)} 张图片")

    def clear_images(self):
        if not self.images:
            return
        for item in self.images:
            if item.get("temp"):
                try:
                    os.remove(item["path"])
                except Exception:
                    pass
        self.images.clear()
        self._refresh_list()
        self._clear_preview()
        self._update_action_state()
        self.lbl_count.configure(text="0")
        self._set_status("列表已清空")

    def paste_clipboard(self):
        try:
            data = ImageGrab.grabclipboard()
        except Exception as exc:
            messagebox.showerror("粘贴失败", f"读取剪贴板失败：{exc}", parent=self)
            return
        if data is None:
            self._set_status("剪贴板里没有图片，可先截图或复制图片")
            return
        if isinstance(data, list):
            files = [f for f in data if f.lower().endswith(IMAGE_EXTS)]
            if files:
                self._add_paths(files)
            else:
                self._set_status("剪贴板中是文件而非图片")
            return
        # PIL.Image
        name = time.strftime("剪贴板_%H%M%S") + ".png"
        path = os.path.join(self.tempdir, name)
        try:
            data.convert("RGB").save(path, "PNG")
        except Exception as exc:
            messagebox.showerror("粘贴失败", str(exc), parent=self)
            return
        self.images.append({"path": path, "name": name, "size": data.size, "temp": True})
        self._refresh_list()
        self._update_action_state()
        self._set_status(f"已从剪贴板粘贴图片（{data.size[0]}×{data.size[1]}）")

    def _on_drop(self, event):
        try:
            paths = self.tk.splitlist(event.data)
        except Exception:
            paths = [event.data]
        self._add_paths([p for p in paths if os.path.exists(p)])

    # ------------------------------------------------------------ 预览
    def _show_selected_preview(self):
        idxs = self._selected_indexes()
        if not idxs:
            return
        idx = idxs[0]
        if idx >= len(self.images):
            return
        item = self.images[idx]
        try:
            img = Image.open(item["path"])
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                bg = Image.new("RGB", img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[-1])
                img = bg
            else:
                img = img.convert("RGB")
        except Exception as exc:
            self._clear_preview()
            self._set_status(f"无法预览：{exc}")
            return
        self._preview_src = img
        self._zoom = 1.0
        self._off = [0, 0]
        w, h = img.size
        self.lbl_meta.configure(
            text=f"{short_name(item['name'], 42)}   ·   {w}×{h}   ·   {human_size(os.path.getsize(item['path']))}")
        self._render_preview()

    def _clear_preview(self):
        self._preview_src = None
        self._tk_img = None
        self.canvas.delete("all")
        self.lbl_meta.configure(text="尚未选择图片")
        self._draw_placeholder()

    def _draw_placeholder(self):
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if cw < 20 or ch < 20:
            return
        self.canvas.delete("all")
        self.canvas.create_text(
            cw / 2, ch / 2 - 10, justify="center", width=max(120, cw - 48),
            text="拖入图片，或点击左侧「添加图片」",
            fill="#A6ADBA", font=(UI_FONT, 10))
        self.canvas.create_text(
            cw / 2, ch / 2 + 18, justify="center", width=max(120, cw - 48),
            text="支持 PNG / JPG / BMP / WEBP / TIFF，可批量",
            fill="#C2C8D2", font=(UI_FONT, 9))

    def _render_preview(self):
        self.canvas.delete("all")
        if self._preview_src is None:
            self._draw_placeholder()
            return
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if cw < 20 or ch < 20:
            return
        img = self._preview_src
        w, h = img.size
        base = min((cw - 16) / w, (ch - 16) / h, 1.0)
        scale = base * self._zoom
        tw, th = max(1, int(w * scale)), max(1, int(h * scale))
        ratio = min(1.0, 2400 / max(tw, th))
        render = img.resize((max(1, int(tw * ratio)), max(1, int(th * ratio))), Image.LANCZOS)
        self._tk_img = ImageTk.PhotoImage(render)
        ox = (cw - tw) / 2 + self._off[0]
        oy = (ch - th) / 2 + self._off[1]
        self.canvas.create_image(ox, oy, anchor="nw", image=self._tk_img)
        self.canvas.create_text(cw - 10, ch - 8, anchor="se",
                                text=f"{int(scale * 100)}%  ·  Ctrl+滚轮缩放",
                                fill="#B0B7C3", font=(UI_FONT, 8))

    def _on_canvas_resize(self, event):
        if self._render_job:
            self.after_cancel(self._render_job)
        self._render_job = self.after(90, self._render_preview)

    def zoom_preview(self, factor):
        if self._preview_src is None:
            return
        self._zoom = max(0.2, min(8.0, self._zoom * factor))
        self._render_preview()

    def fit_preview(self):
        if self._preview_src is None:
            return
        self._zoom = 1.0
        self._off = [0, 0]
        self._render_preview()

    def _on_wheel(self, event):
        self.zoom_preview(1.1 if event.delta > 0 else 0.9)

    def _on_pan_start(self, event):
        self._drag = (event.x, event.y, self._off[0], self._off[1])

    def _on_pan_move(self, event):
        if not self._drag or self._preview_src is None:
            return
        x0, y0, ox, oy = self._drag
        self._off = [ox + (event.x - x0), oy + (event.y - y0)]
        self._render_preview()

    # ------------------------------------------------------------ 识别
    def _provider(self):
        p = self.online_opt.get("provider", "ocrspace")
        return PROVIDERS.get(p, PROVIDERS["ocrspace"])

    def _refresh_mode_ui(self):
        """标题、副标题、状态灯、按钮文案随识别方式变化。"""
        online = self.engine_mode == "online"
        short = self._provider()["short"]
        self.title(f"{APP_NAME} · {'在线识别' if online else '离线版'} v{APP_VERSION}")
        self.lbl_sub.configure(
            text=(f"在线识别 · 图片会上传到 {short}" if online
                  else "本地识别 · 无需联网 · 图片不外传"),
            fg=C["amber"] if online else C["muted"])
        self._refresh_engine_label()
        self._update_action_state()

    def _refresh_engine_label(self):
        if self.engine_mode == "online":
            self.lbl_engine.configure(text=f"● 在线识别 · {self._provider()['short']}",
                                      fg=C["amber"])
        elif self.engine is not None:
            self.lbl_engine.configure(text="● 引擎就绪 · 离线", fg=C["green"])
        elif self._engine_ok is False:
            self.lbl_engine.configure(text="● 引擎异常", fg=C["red"])
        else:
            self.lbl_engine.configure(text="● 引擎加载中", fg=C["muted"])

    def _load_engine_bg(self):
        if self.engine_mode == "online" and not self.var_fallback.get():
            return  # 纯在线模式不必占用内存加载本地模型

        def job():
            try:
                eng = self._get_engine(False)
                self.q.put(("engine", eng is not None))
            except Exception as exc:
                self.q.put(("engine_error", str(exc)))
        threading.Thread(target=job, daemon=True).start()

    def _get_engine(self, high_precision):
        with self._engine_lock:
            if self.engine is not None:
                return self.engine
            _prepare_ocr_runtime()
            from rapidocr_onnxruntime import RapidOCR
            self.engine = RapidOCR()
            self.engine_high = high_precision
            return self.engine

    def start_ocr(self):
        if self.busy:
            return
        if not self.images:
            messagebox.showinfo("还没有图片", "请先添加图片，或把图片拖进窗口。", parent=self)
            return

        online = self.engine_mode == "online"
        if online and self.online_opt["provider"] == "baidu":
            if not (self.online_opt["baidu_ak"].strip() and self.online_opt["baidu_sk"].strip()):
                if messagebox.askyesno(
                        "在线识别未配置",
                        "还没有填写百度 OCR 的 API Key / Secret Key。\n现在去设置里填写吗？",
                        parent=self):
                    self.open_settings()
                return

        self.busy = True
        self._fell_back = False
        self.progress.configure(value=0)
        self._update_action_state()

        jobs = [{"path": i["path"], "name": i["name"]} for i in self.images]
        opts = {
            "online": dict(self.online_opt) if online else None,
            "fallback": bool(self.var_fallback.get()),
            "high_precision": self.var_high.get(),
            "merge_paragraphs": self.var_merge.get(),
        }

        def boot():
            try:
                if online:
                    self._set_status_async(f"正在上传识别 · {self._provider()['short']}…")
                    engine = None
                else:
                    self._set_status_async("正在加载识别引擎…")
                    engine = self._get_engine(opts["high_precision"])
                OcrWorker(self, engine, jobs, opts).start()
            except Exception as exc:
                self.q.put(("error", f"识别引擎加载失败：{exc}"))

        threading.Thread(target=boot, daemon=True).start()

    def _poll_queue(self):
        if self._closing:
            return
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "status":
                    self._set_status(msg[1])
                elif kind == "note":
                    self._set_status(msg[1])
                elif kind == "fallback":
                    self._fell_back = True
                elif kind == "part":
                    _, name, text, cost = msg
                    self.blocks.append((name, text, cost))
                elif kind == "progress":
                    self.progress.configure(value=msg[1])
                elif kind == "done":
                    self._on_ocr_done()
                elif kind == "error":
                    self.busy = False
                    self._update_action_state()
                    self._set_status("识别失败")
                    messagebox.showerror("识别失败", msg[1], parent=self)
                elif kind == "engine":
                    self._engine_ok = bool(msg[1])
                    self._refresh_engine_label()
                elif kind == "engine_error":
                    self._engine_ok = False
                    self._refresh_engine_label()
                elif kind == "selftest":
                    self._on_selftest(bool(msg[1]), str(msg[2]))
        except queue.Empty:
            pass
        self._poll_job = self.after(80, self._poll_queue)

    def _on_ocr_done(self):
        self.busy = False
        self._update_action_state()
        if not self.blocks:
            self._set_status("识别完成，但没有找到文字")
            return
        parts = []
        total_cost = sum(b[2] for b in self.blocks)
        single = len(self.blocks) == 1
        for name, text, cost in self.blocks:
            body = text.strip()
            if single:
                parts.append(body)
            else:
                parts.append(f"【{name}】\n{body}" if body else f"【{name}】\n（未识别到文字）")
        chunk = "\n\n".join(p for p in parts if p is not None).strip()

        cur = self.text.get("1.0", "end-1c").strip()
        if cur:
            self.text.insert("end", "\n\n" + "—" * 26 + "\n" + chunk)
        else:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", chunk)
        self.text.see("end")
        self._update_words()

        chars = sum(len(b[1]) for b in self.blocks)
        tail = " · 含本地回落" if getattr(self, "_fell_back", False) else ""
        self._set_status(f"识别完成 · {len(self.blocks)} 张图片 · {chars} 字 · "
                         f"耗时 {total_cost:.1f}s{tail}")
        self.progress.configure(value=100)
        self.after(700, lambda: self.progress.configure(value=0))
        self.blocks = []

    def _update_action_state(self):
        state = "disabled" if self.busy else "normal"
        label = "在线识别" if self.engine_mode == "online" else "开始识别"
        self.btn_run.configure(state=state,
                               text="识别中…" if self.busy else f"{label}  F5")
        for b in (self.btn_add, self.btn_paste, self.btn_del, self.btn_clear):
            b.configure(state=state)

    def _set_status(self, text):
        self.lbl_status.configure(text=text)

    def _set_status_async(self, text):
        self.q.put(("status", text))

    # ------------------------------------------------------------ 结果操作
    def _on_text_modified(self, event=None):
        self._update_words()
        self.text.edit_modified(False)

    def _update_words(self):
        content = self.text.get("1.0", "end-1c")
        n = len(re.sub(r"\s", "", content))
        self.lbl_words.configure(text=f"{n} 字")

    def copy_result(self):
        content = self.text.get("1.0", "end-1c").strip()
        if not content:
            self._set_status("没有可复制的内容")
            return
        self.clipboard_clear()
        self.clipboard_append(content)
        self.update()
        self._set_status(f"已复制 {len(content)} 个字符到剪贴板")

    def save_result(self):
        content = self.text.get("1.0", "end-1c").strip()
        if not content:
            self._set_status("没有可保存的内容")
            return
        default = "识别结果.txt"
        if self.images:
            stem = os.path.splitext(self.images[0]["name"])[0]
            default = f"{stem}.txt"
        path = filedialog.asksaveasfilename(
            title="保存识别结果", defaultextension=".txt",
            initialfile=default, filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
            parent=self)
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig") as f:
                f.write(content)
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self._set_status(f"已保存到 {path}")

    def clear_result(self):
        self.text.delete("1.0", "end")
        self._update_words()
        self._set_status("结果已清空")

    # ------------------------------------------------------------ 设置 / 关于
    def open_settings(self):
        win = self._settings_win
        if win is not None and win.winfo_exists():
            win.deiconify()
            win.lift()
            win.focus_force()
            return

        win = tk.Toplevel(self)
        self._settings_win = win
        win.title("设置")
        win.configure(bg=C["card"])
        win.resizable(False, False)
        win.transient(self)
        try:
            win.iconbitmap(res_path(os.path.join("assets", "app.ico")))
        except Exception:
            pass
        win.bind("<Destroy>", self._on_settings_destroy)

        pad = 26
        body = tk.Frame(win, bg=C["card"])
        body.pack(fill="both", expand=True, padx=pad, pady=(16, 4))

        head = tk.Frame(body, bg=C["card"])
        head.pack(fill="x")
        tk.Label(head, text="设置", bg=C["card"], fg=C["text"],
                 font=(UI_FONT, 13, "bold")).pack(side="left")
        tk.Label(head, text="调整后点「保存」生效", bg=C["card"], fg=C["muted"],
                 font=(UI_FONT, 9)).pack(side="right", pady=(4, 0))

        # -------- 识别引擎（本地 / 在线）
        tk.Label(body, text="识别引擎", bg=C["card"], fg=C["muted"],
                 font=(UI_FONT, 9, "bold")).pack(anchor="w", pady=(16, 0))

        v_mode = tk.StringVar(value=self.engine_mode)
        v_provider = tk.StringVar(value=self.online_opt["provider"])
        v_key = tk.StringVar(value=self.online_opt["ocrspace_key"])
        v_ak = tk.StringVar(value=self.online_opt["baidu_ak"])
        v_sk = tk.StringVar(value=self.online_opt["baidu_sk"])
        v_fallback = tk.BooleanVar(value=self.var_fallback.get())

        modes = tk.Frame(body, bg=C["card"])
        modes.pack(fill="x", pady=(8, 0))
        modes.columnconfigure(1, weight=1)
        for i, (val, title, desc) in enumerate((
                ("local", "本地离线", "不联网，图片不离开本机"),
                ("online", "在线识别", "图片会上传到在线服务，需联网"))):
            tk.Radiobutton(modes, text=title, value=val, variable=v_mode,
                           bg=C["card"], fg=C["text"], activebackground=C["card"],
                           activeforeground=C["text"], selectcolor=C["card"],
                           font=(UI_FONT, 10), cursor="hand2", bd=0,
                           highlightthickness=0, anchor="w", padx=0, pady=0,
                           ).grid(row=i, column=0, sticky="w", pady=(0 if i == 0 else 4))
            tk.Label(modes, text=desc, bg=C["card"], fg=C["muted"],
                     font=(UI_FONT, 8)).grid(row=i, column=1, sticky="w", padx=(12, 0))

        online_box = tk.Frame(body, bg=C["card"])
        online_box.pack(fill="x", padx=(25, 0), pady=(7, 0))

        top = tk.Frame(online_box, bg=C["card"])
        top.pack(fill="x")
        tk.Label(top, text="服务", bg=C["card"], fg=C["muted"],
                 font=(UI_FONT, 9)).pack(side="left")
        keys = ("ocrspace", "baidu")
        cb = ttk.Combobox(top, state="readonly", width=25, font=(UI_FONT, 9),
                          values=[PROVIDERS[k]["label"] for k in keys])
        cb.current(keys.index(self.online_opt["provider"]))
        cb.pack(side="left", padx=(10, 8), ipady=2)

        fields = tk.Frame(online_box, bg=C["card"])
        fields.pack(fill="x")

        def build_fields():
            for child in fields.winfo_children():
                child.destroy()
            p = v_provider.get()
            if p == "baidu":
                self._cred_row(fields, "API Key", v_ak)
                self._cred_row(fields, "Secret Key", v_sk)
            else:
                self._cred_row(fields, "API Key", v_key)
            # 这条提示同时用作「测试连接」的结果输出
            self._settings_test_lbl = tk.Label(
                fields, text=PROVIDERS[p]["hint"], bg=C["card"], fg="#8A929E",
                font=(UI_FONT, 8), justify="left", wraplength=430, anchor="w")
            self._settings_test_lbl.pack(fill="x", pady=(4, 0))

        def on_provider(_=None):
            v_provider.set(keys[cb.current()])
            build_fields()
            refit = getattr(self, "_settings_refit", None)
            if refit is not None:
                refit()

        cb.bind("<<ComboboxSelected>>", on_provider)
        ttk.Button(top, text="测试连接", style="Mini.TButton",
                   command=lambda: self._test_online(v_provider, v_key, v_ak, v_sk)
                   ).pack(side="left")
        ttk.Button(top, text="获取 Key", style="Mini.TButton",
                   command=lambda: self._open_key_page(v_provider.get())
                   ).pack(side="left", padx=(6, 0))

        tk.Checkbutton(body, text="在线识别失败时自动改用本地识别", variable=v_fallback,
                       bg=C["card"], fg=C["text"], activebackground=C["card"],
                       activeforeground=C["text"], selectcolor=C["card"],
                       font=(UI_FONT, 9), cursor="hand2", bd=0, highlightthickness=0,
                       anchor="w", padx=0, pady=0).pack(anchor="w", padx=(25, 0), pady=(7, 0))
        build_fields()

        # -------- 识别选项
        tk.Frame(body, bg=C["border"], height=1).pack(fill="x", pady=(13, 10))
        tk.Label(body, text="识别选项", bg=C["card"], fg=C["muted"],
                 font=(UI_FONT, 9, "bold")).pack(anchor="w")

        v_high = tk.BooleanVar(value=self.var_high.get())
        v_merge = tk.BooleanVar(value=self.var_merge.get())
        high_row = self._option_row(
            body, v_high, "高精度模式",
            "先把小图、模糊图放大再识别，适合截图与小字号；速度稍慢。")
        self._option_row(body, v_merge, "整理段落",
                         "把折行的句子接成完整段落；表格、表单类图片建议关闭。")

        def sync_high(*_):
            online = v_mode.get() == "online"
            high_row["chk"].configure(state="disabled" if online else "normal")
            high_row["desc"].configure(
                text=("在线识别时由服务商处理，此选项不生效。" if online
                      else "先把小图、模糊图放大再识别，适合截图与小字号；速度稍慢。"),
                fg="#AEB4BE" if online else C["muted"])
        v_mode.trace_add("write", sync_high)
        sync_high()

        tk.Frame(body, bg=C["border"], height=1).pack(fill="x", pady=(14, 12))

        tk.Label(body, text="关于", bg=C["card"], fg=C["muted"],
                 font=(UI_FONT, 9, "bold")).pack(anchor="w")

        about = tk.Frame(body, bg=C["card"])
        about.pack(fill="x", pady=(9, 0))
        logo = tk.Canvas(about, width=34, height=34, bg=C["card"], highlightthickness=0)
        logo.pack(side="left", padx=(0, 11))
        self._round_rect(logo, 1, 1, 33, 33, 9, fill=C["primary"], outline="")
        logo.create_text(17, 17, text="字", fill="#FFFFFF", font=(UI_FONT, 13, "bold"))

        info = tk.Frame(about, bg=C["card"])
        info.pack(side="left")
        tk.Label(info, text=f"图片转文字   v{APP_VERSION}", bg=C["card"],
                 fg=C["text"], font=(UI_FONT, 10, "bold")).pack(anchor="w")
        tk.Label(info, text="本地 OCR 引擎 · 可选在线识别 · 默认不联网", bg=C["card"],
                 fg=C["muted"], font=(UI_FONT, 9)).pack(anchor="w", pady=(2, 0))

        gh = tk.Frame(body, bg=C["card"])
        gh.pack(fill="x", pady=(14, 0))
        tk.Label(gh, text="作者 GitHub", bg=C["card"], fg=C["muted"],
                 font=(UI_FONT, 9)).pack(side="left")
        link = tk.Label(gh, text=f"{GITHUB_HANDLE}  ↗", bg=C["card"], fg=C["primary"],
                        font=(UI_FONT, 10, "underline"), cursor="hand2")
        link.pack(side="left", padx=(12, 10))
        link.bind("<Button-1>", lambda e: self._open_github())
        link.bind("<Enter>", lambda e: link.configure(fg=C["primary_d"]))
        link.bind("<Leave>", lambda e: link.configure(fg=C["primary"]))
        ttk.Button(gh, text="复制账号", style="Mini.TButton",
                   command=self._copy_github).pack(side="left")

        foot = tk.Frame(win, bg=C["card"])
        foot.pack(fill="x", padx=pad, pady=(16, 14))
        ttk.Button(foot, text="保存", style="Primary.TButton",
                   command=lambda: self._apply_settings(
                       win, v_mode, v_provider, v_key, v_ak, v_sk,
                       v_high, v_merge, v_fallback)
                   ).pack(side="right")
        ttk.Button(foot, text="取消", style="Ghost.TButton",
                   command=win.destroy).pack(side="right", padx=(0, 8))

        win.bind("<Escape>", lambda e: win.destroy())

        win.update_idletasks()
        aw, ah = self._work_area()
        w = max(566, win.winfo_reqwidth())
        x = max(8, min(self.winfo_rootx() + (self.winfo_width() - w) // 2, aw - w - 8))
        y = self.winfo_rooty() + max(30, (self.winfo_height() - win.winfo_reqheight()) // 3)

        def refit():
            """切换服务商时字段数量变化，按内容重新定尺寸并保证不越出工作区。"""
            nonlocal y
            win.update_idletasks()
            ww = max(566, win.winfo_reqwidth())
            hh = min(win.winfo_reqheight(), ah - 40)
            win.geometry(f"{ww}x{hh}+{x}+{max(8, y)}")
            win.update_idletasks()
            # 标题栏等边框高度用实测值修正，避免压住任务栏
            bottom = win.winfo_rooty() + win.winfo_height()
            if bottom > ah - 8:
                y = max(8, y - (bottom - ah + 8))
                win.geometry(f"{ww}x{hh}+{x}+{y}")

        self._settings_refit = refit
        refit()
        win.grab_set()
        win.focus_set()

    def _option_row(self, parent, var, title, desc):
        row = tk.Frame(parent, bg=C["card"])
        row.pack(fill="x", pady=(9, 0))
        chk = tk.Checkbutton(row, text=title, variable=var, bg=C["card"], fg=C["text"],
                             activebackground=C["card"], activeforeground=C["text"],
                             selectcolor=C["card"], font=(UI_FONT, 10), cursor="hand2",
                             bd=0, highlightthickness=0, anchor="w",
                             padx=0, pady=0, disabledforeground="#AEB4BE")
        chk.pack(anchor="w")
        lbl = tk.Label(row, text=desc, bg=C["card"], fg=C["muted"], font=(UI_FONT, 9),
                       justify="left", wraplength=486)
        lbl.pack(anchor="w", padx=(25, 0), pady=(3, 0))
        return {"chk": chk, "desc": lbl}

    def _cred_row(self, parent, title, var):
        row = tk.Frame(parent, bg=C["card"])
        row.pack(fill="x", pady=(4, 0))
        tk.Label(row, text=title, width=10, anchor="w", bg=C["card"], fg=C["muted"],
                 font=(UI_FONT, 9)).pack(side="left")
        ent = tk.Entry(row, textvariable=var, font=(UI_FONT, 9), relief="flat", bd=0,
                       bg=C["soft"], fg=C["text"], insertbackground=C["text"],
                       highlightthickness=1, highlightbackground=C["border"],
                       highlightcolor=C["primary"])
        ent.pack(side="left", fill="x", expand=True, ipady=4)
        return ent

    def _on_settings_destroy(self, event):
        if event.widget is not self._settings_win:
            return
        self._settings_win = None
        self._settings_test_lbl = None
        self._settings_refit = None

    def _test_online(self, v_provider, v_key, v_ak, v_sk):
        lbl = self._settings_test_lbl
        if lbl is None or not lbl.winfo_exists():
            return
        lbl.configure(text="正在测试连接，请稍候…", fg=C["muted"])
        opt = {
            "provider": v_provider.get(),
            "ocrspace_key": v_key.get().strip(),
            "baidu_ak": v_ak.get().strip(),
            "baidu_sk": v_sk.get().strip(),
        }

        def job():
            try:
                self.q.put(("selftest", True, online_selftest(opt)))
            except OnlineError as exc:
                self.q.put(("selftest", False, str(exc)))
            except Exception as exc:
                self.q.put(("selftest", False, f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=job, daemon=True).start()

    def _on_selftest(self, ok, msg):
        lbl = self._settings_test_lbl
        if lbl is not None and lbl.winfo_exists():
            lbl.configure(text=("✓ " if ok else "✗ ") + msg,
                          fg=C["green"] if ok else C["red"])
            refit = getattr(self, "_settings_refit", None)
            if refit is not None:
                refit()      # 结果可能换行，窗口跟着重排，避免按钮被挤出
        self._set_status(msg)

    def _apply_settings(self, win, v_mode, v_provider, v_key, v_ak, v_sk, v_high,
                        v_merge, v_fallback):
        mode = v_mode.get()
        provider = v_provider.get()
        short = PROVIDERS.get(provider, PROVIDERS["ocrspace"])["short"]

        if mode == "online" and not self.cfg.get("online_ack"):
            ok = messagebox.askyesno(
                "启用在线识别",
                f"在线识别会把所选图片上传到第三方服务（{short}）进行识别。\n\n"
                "· 上传内容仅为你添加的图片，不会上传其他文件\n"
                "· 服务商可能按其隐私条款留存上传内容\n"
                "· 可随时切回「本地离线」，本地识别不联网\n\n"
                "确定启用在线识别吗？",
                icon="warning", parent=win)
            if not ok:
                return
            self.cfg["online_ack"] = True

        self.engine_mode = mode
        self.online_opt.update({
            "provider": provider,
            "ocrspace_key": v_key.get().strip(),
            "baidu_ak": v_ak.get().strip(),
            "baidu_sk": v_sk.get().strip(),
        })
        self.var_high.set(v_high.get())
        self.var_merge.set(v_merge.get())
        self.var_fallback.set(bool(v_fallback.get()))
        self._save_cfg()
        win.destroy()
        self._refresh_mode_ui()
        self._set_status(f"设置已保存 · {'在线识别（' + short + '）' if mode == 'online' else '本地离线'}")

    def _open_key_page(self, provider):
        url = PROVIDERS.get(provider, {}).get("key_url", "")
        if not url:
            return
        try:
            if webbrowser.open(url):
                self._set_status(f"已在浏览器打开 {url}（需联网申请）")
                return
        except Exception:
            pass
        self.clipboard_clear()
        self.clipboard_append(url)
        self.update()
        self._set_status("未能打开浏览器，申请地址已复制到剪贴板")

    def _open_github(self):
        ok = False
        try:
            ok = webbrowser.open(GITHUB_URL)
        except Exception:
            ok = False
        if ok:
            self._set_status(f"已在浏览器打开 {GITHUB_URL}（需联网）")
        else:
            self._copy_github()
            self._set_status("未能打开浏览器，GitHub 地址已复制到剪贴板")

    def _copy_github(self):
        self.clipboard_clear()
        self.clipboard_append(GITHUB_URL)
        self.update()
        self._set_status("GitHub 地址已复制到剪贴板")

    # ------------------------------------------------------------ 退出
    def _on_close(self):
        self._closing = True
        try:
            self.after_cancel(self._poll_job)
        except Exception:
            pass
        self._save_cfg()
        try:
            shutil.rmtree(self.tempdir, ignore_errors=True)
        except Exception:
            pass
        self.destroy()


def main():
    # 高 DPI 清晰度
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
