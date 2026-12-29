#!/usr/bin/env python3
"""
Chatterbox multilingual TTS — OpenAI-compatible /v1/audio/speech for Xevo coach.

Serves both English and Spanish (and other language_ids) on :8890.
The coach router POSTs { input, model, voice, language, response_format }
to XEVO_TTS_BASE_URL / XEVO_TTS_ES_BASE_URL.

Env:
  CHATTERBOX_HOST       bind host (default 127.0.0.1)
  CHATTERBOX_PORT       bind port (default 8890)
  CHATTERBOX_DEVICE     cuda | cpu (default cuda)
  CHATTERBOX_LANGUAGE   default language_id when request omits language (default en)
  CHATTERBOX_VOICE_REF  optional reference wav for voice cloning
  CHATTERBOX_EXAGGERATION  default 0.5
  CHATTERBOX_CFG_WEIGHT    default 0.5
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import threading
import time
from typing import Any, Optional

import numpy as np
import soundfile as sf
import torch
import uvicorn
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

try:
    import lameenc
except Exception:
    lameenc = None  # type: ignore[assignment]

# Resemble's chatterbox expects perth.PerthImplicitWatermarker; the PyPI `perth`
# stub does not ship it. Provide a no-op so multilingual TTS can load.
try:
    import perth as _perth

    if getattr(_perth, "PerthImplicitWatermarker", None) is None:

        class _NoopWatermarker:
            def apply_watermark(self, wav, sample_rate=None, **kwargs):
                return wav

        _perth.PerthImplicitWatermarker = _NoopWatermarker  # type: ignore[attr-defined]
except Exception:
    pass

HOST = os.environ.get("CHATTERBOX_HOST", "127.0.0.1")
PORT = int(os.environ.get("CHATTERBOX_PORT", "8890"))
DEVICE = os.environ.get("CHATTERBOX_DEVICE", "cuda" if torch.cuda.is_available() else "cpu")
LANGUAGE = os.environ.get("CHATTERBOX_LANGUAGE", "en")
VOICE_REF = os.environ.get("CHATTERBOX_VOICE_REF", "").strip() or None
DEFAULT_EXAG = float(os.environ.get("CHATTERBOX_EXAGGERATION", "0.5"))
DEFAULT_CFG = float(os.environ.get("CHATTERBOX_CFG_WEIGHT", "0.5"))
MODEL_ID = "ResembleAI/chatterbox"

app = FastAPI(title="Xevo Chatterbox TTS", version="1.1")
_lock = threading.Lock()
_model = None
_loaded_at: Optional[float] = None


def get_model():
    global _model, _loaded_at
    if _model is not None:
        return _model
    with _lock:
        if _model is not None:
            return _model
        print(f"[chatterbox] loading multilingual on {DEVICE}…", flush=True)
        t0 = time.time()
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS

        _model = ChatterboxMultilingualTTS.from_pretrained(device=DEVICE)
        _loaded_at = time.time()
        print(f"[chatterbox] ready in {_loaded_at - t0:.1f}s sr={_model.sr}", flush=True)
        return _model


class SpeechRequest(BaseModel):
    input: str = Field(..., min_length=1)
    model: Optional[str] = None
    voice: Optional[str] = None
    response_format: Optional[str] = "mp3"
    language: Optional[str] = None
    audio_prompt_path: Optional[str] = None
    exaggeration: Optional[float] = None
    cfg_weight: Optional[float] = None


@app.get("/health")
def health():
    return {
        "ok": True,
        "loaded": _model is not None,
        "device": DEVICE,
        "language": LANGUAGE,
        "model_id": MODEL_ID,
        "voice_ref": VOICE_REF,
    }


@app.get("/v1/models")
def list_models():
    return {
        "object": "list",
        "data": [
            {
                "id": MODEL_ID,
                "object": "model",
                "owned_by": "resemble",
                "loaded": _model is not None,
            }
        ],
    }


@app.post("/v1/audio/speech")
def audio_speech(
    body: SpeechRequest,
    authorization: Optional[str] = Header(default=None),
):
    # Auth is optional locally; Railway/ngrok may pass a bearer key we ignore.
    _ = authorization
    text = (body.input or "").strip()
    if not text:
        raise HTTPException(400, "input is required")

    # Prefer explicit language; else infer from voice label; else env default.
    voice = (body.voice or "").strip().lower()
    inferred = "es" if voice.endswith("-es") or voice == "es" else ("en" if voice.endswith("-en") or voice == "en" else "")
    lang = (body.language or inferred or LANGUAGE).strip().lower() or "en"
    if lang.startswith("es"):
        lang = "es"
    elif lang.startswith("en"):
        lang = "en"
    prompt = (body.audio_prompt_path or VOICE_REF or "").strip() or None
    exaggeration = body.exaggeration if body.exaggeration is not None else DEFAULT_EXAG
    cfg_weight = body.cfg_weight if body.cfg_weight is not None else DEFAULT_CFG
    fmt = (body.response_format or "mp3").lower()
    if fmt not in ("wav", "pcm", "mp3"):
        raise HTTPException(400, f"unsupported response_format: {fmt}")

    model = get_model()
    t0 = time.time()
    kwargs: dict[str, Any] = {
        "language_id": lang,
        "exaggeration": exaggeration,
        "cfg_weight": cfg_weight,
    }
    if prompt:
        kwargs["audio_prompt_path"] = prompt

    with _lock:
        try:
            wav = model.generate(text, **kwargs)
        except TypeError:
            # Older chatterbox builds may not take exaggeration/cfg on multilingual.
            kwargs.pop("exaggeration", None)
            kwargs.pop("cfg_weight", None)
            wav = model.generate(text, **kwargs)

    if isinstance(wav, torch.Tensor):
        audio_np = wav.detach().float().cpu().numpy()
    else:
        audio_np = np.asarray(wav, dtype=np.float32)
    if audio_np.ndim > 1:
        # (channels, samples) -> (samples, channels) for soundfile
        audio_np = np.squeeze(audio_np)
        if audio_np.ndim > 1 and audio_np.shape[0] <= 8:
            audio_np = audio_np.T

    wav_buf = io.BytesIO()
    sf.write(wav_buf, audio_np, int(model.sr), format="WAV", subtype="PCM_16")
    wav_bytes = wav_buf.getvalue()
    audio = wav_bytes
    media_type = "audio/wav"
    if fmt == "mp3":
        mp3 = encode_mp3(audio_np, int(model.sr), wav_bytes)
        if mp3:
            audio = mp3
            media_type = "audio/mpeg"
    print(
        f"[chatterbox] gen ok lang={lang} chars={len(text)} "
        f"sec={time.time() - t0:.2f} bytes={len(audio)} fmt={media_type}",
        flush=True,
    )
    return Response(content=bytes(audio), media_type=media_type)


def encode_mp3(audio_np: np.ndarray, sample_rate: int, wav_bytes: bytes) -> Optional[bytes]:
    pcm = np.clip(np.asarray(audio_np, dtype=np.float32), -1.0, 1.0)
    if pcm.ndim > 1:
        pcm = np.squeeze(pcm)
    pcm_i16 = (pcm * 32767.0).astype(np.int16)
    if lameenc is not None:
        try:
            encoder = lameenc.Encoder()
            encoder.set_bit_rate(64)
            encoder.set_in_sample_rate(sample_rate)
            encoder.set_channels(1)
            encoder.set_quality(2)
            return bytes(encoder.encode(pcm_i16.tobytes()) + encoder.flush())
        except Exception as e:
            print(f"[chatterbox] lameenc mp3 failed: {e}", flush=True)
    ffmpeg = os.environ.get("FFMPEG_PATH", "").strip() or shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "wav", "-i", "pipe:0", "-codec:a", "libmp3lame", "-b:a", "64k", "-f", "mp3", "pipe:1"],
            input=wav_bytes,
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
        print(f"[chatterbox] ffmpeg mp3 failed: {proc.stderr[-200:]!r}", flush=True)
    except Exception as e:
        print(f"[chatterbox] ffmpeg mp3 failed: {e}", flush=True)
    return None


def warm_generate() -> None:
    model = get_model()
    t0 = time.time()
    with _lock:
        model.generate("Ready.", language_id=LANGUAGE)
    print(f"[chatterbox] warmup gen in {time.time() - t0:.2f}s", flush=True)


@app.post("/v1/load")
def load_model():
    get_model()
    return JSONResponse({"ok": True, "model": MODEL_ID, "loaded_at": _loaded_at})


if __name__ == "__main__":
    # Warm on boot so the first coach speech isn't a cold download or CUDA compile.
    try:
        warm_generate()
    except Exception as e:
        print(f"[chatterbox] warm-load failed (will retry on first request): {e}", flush=True)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
