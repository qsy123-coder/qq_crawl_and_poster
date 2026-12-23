# -*- coding: utf-8 -*-
"""合并记录的视觉筛选：CLIP 零样本 + 动漫/真人脸。

模型不存在时返回 (True, 0)（不阻断流程，交给人工审核）。
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = ROOT / "models" / "clip"
ANIME_XML = ROOT / "models" / "lbpcascade_animeface.xml"

KEEP = ["anime illustration of a beautiful girl", "anime girl artwork",
        "photo of a beautiful woman", "cosplay photo of a beautiful woman",
        "video game screenshot of an anime girl"]
DROP = ["screenshot of a chat conversation with text", "screenshot of a text document",
        "meme image with text", "screenshot of a web page with text",
        "screenshot of a software user interface with menus and buttons"]

_ready = False
_ok = False
_vs = _ts = _tok = None
_te = None
_anime = _human = None
_np = None
_cv2 = None


def _load():
    global _ready, _ok, _vs, _ts, _tok, _te, _anime, _human, _np, _cv2
    if _ready:
        return _ok
    _ready = True
    try:
        import numpy as np
        import cv2
        import onnxruntime as ort
        from tokenizers import Tokenizer
        _np, _cv2 = np, cv2
        if not (MODEL_DIR / "vision_model_quantized.onnx").is_file():
            return False
        _tok = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
        _tok.enable_truncation(max_length=77)
        _tok.enable_padding(length=77)
        _vs = ort.InferenceSession(str(MODEL_DIR / "vision_model_quantized.onnx"),
                                   providers=["CPUExecutionProvider"])
        _ts = ort.InferenceSession(str(MODEL_DIR / "text_model_quantized.onnx"),
                                   providers=["CPUExecutionProvider"])
        ids = np.array([_tok.encode(p).ids for p in KEEP + DROP], dtype=np.int64)
        _te = _ts.run(None, {"input_ids": ids})[0]
        _te /= np.linalg.norm(_te, axis=1, keepdims=True)
        if ANIME_XML.is_file():
            _anime = cv2.CascadeClassifier(str(ANIME_XML))
        _human = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        _ok = True
    except Exception:
        _ok = False
    return _ok


def _clip(path: str):
    im = _cv2.imread(path)
    if im is None:
        return None
    if im.ndim == 2:
        im = _cv2.cvtColor(im, _cv2.COLOR_GRAY2BGR)
    h, w = im.shape[:2]
    if h < 16 or w < 16:
        return None
    s = 224 / min(h, w)
    im = _cv2.resize(im, (max(224, int(w * s)), max(224, int(h * s))))
    h, w = im.shape[:2]
    im = im[(h - 224) // 2:(h - 224) // 2 + 224, (w - 224) // 2:(w - 224) // 2 + 224]
    im = _cv2.cvtColor(im, _cv2.COLOR_BGR2RGB).astype(_np.float32) / 255
    mean = _np.array([0.48145466, 0.4578275, 0.40821073], dtype=_np.float32)
    std = _np.array([0.26862954, 0.26130258, 0.27577711], dtype=_np.float32)
    im = ((im - mean) / std).astype(_np.float32)
    im = _np.transpose(im, (2, 0, 1))[None]
    e = _vs.run(None, {"pixel_values": im})[0][0]
    e /= _np.linalg.norm(e)
    sim = e @ _te.T * 100
    ex = _np.exp(sim - sim.max())
    return ex / ex.sum()


def _faces(path: str) -> int:
    im = _cv2.imread(path)
    if im is None:
        return 0
    h, w = im.shape[:2]
    s = min(1.0, 1600 / max(h, w))
    if s < 1:
        im = _cv2.resize(im, (int(w * s), int(h * s)))
    g = _cv2.cvtColor(im, _cv2.COLOR_BGR2GRAY)
    n = 0
    if _anime is not None:
        n += len(_anime.detectMultiScale(g, 1.08, 6, minSize=(24, 24)))
    if _human is not None:
        n += len(_human.detectMultiScale(g, 1.08, 6, minSize=(24, 24)))
    return n


def record_ok(paths: list[str]) -> tuple[bool, float]:
    """任一张图 top-1 是动漫/美女，或有人脸且 keep≥0.25。"""
    if not _load():
        return True, 0.0
    clip_keep = False
    face_any = False
    max_keep = 0.0
    for p in (paths or [])[:8]:
        try:
            pr = _clip(p)
            if pr is not None:
                max_keep = max(max_keep, float(pr[:len(KEEP)].sum()))
                if int(_np.argmax(pr)) < len(KEEP):
                    clip_keep = True
            if _faces(p) > 0:
                face_any = True
        except Exception:
            continue
    return (clip_keep or (face_any and max_keep >= 0.25)), max_keep
