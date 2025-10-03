#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Whisper transcription with faster-whisper (CTranslate2).
- Forces CPU on Windows unless CUDA is explicitly requested AND actually usable.
- Clean stdout: prints ONLY the recognized text on success.
- Rich stderr on failure.
"""

import os
import sys
import argparse

# ---- Make sure import never trips over CUDA/cuDNN on Windows ----
# Disable CUDA visibility **before** importing faster_whisper.
if "CUDA_VISIBLE_DEVICES" not in os.environ:
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
# A few extra guards that some setups check:
os.environ.setdefault("FORCE_CUDA", "0")
os.environ.setdefault("CT2_USE_CUDA", "0")  # harmless if unknown

def _import_model():
    try:
        from faster_whisper import WhisperModel  # type: ignore
        return WhisperModel
    except Exception as e:
        # If import itself complains about cuDNN/CUDA, say it and exit sanely.
        sys.stderr.write(str(e) + "\n")
        sys.exit(1)

def _load_model(name: str, device: str, compute: str):
    WhisperModel = _import_model()
    # Honor explicit cpu
    if device == "cpu":
        return WhisperModel(name, device="cpu", compute_type=compute), "cpu"

    # Try CUDA only if requested AND not masked out
    if device in ("cuda", "auto") and os.environ.get("CUDA_VISIBLE_DEVICES", "") != "":
        try:
            return WhisperModel(name, device="cuda", compute_type=compute), "cuda"
        except Exception as e:
            # Fallback to CPU if CUDA stack is broken
            sys.stderr.write(f"CUDA init failed, falling back to CPU: {e}\n")

    # Final CPU fallback
    return WhisperModel(name, device="cpu", compute_type=("int8" if compute.startswith("int8") else "int8_float32")), "cpu"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="small")
    ap.add_argument("--device", default="auto", choices=["auto","cpu","cuda"])
    ap.add_argument("--compute", default="int8_float32")
    ap.add_argument("--diag", action="store_true")
    ap.add_argument("--warmup", action="store_true")
    ap.add_argument("audio", nargs="?")
    args = ap.parse_args()

    if args.diag:
        print("ok")
        return 0

    if args.warmup:
        try:
            _, used = _load_model(args.model, args.device, args.compute)
            print(f"warm:{used}")
            return 0
        except Exception as e:
            sys.stderr.write(str(e)+"\n")
            return 1

    if not args.audio or not os.path.exists(args.audio):
        sys.stderr.write("audio file missing\n")
        return 1

    try:
        model, used = _load_model(args.model, args.device, args.compute)
        segments, _ = model.transcribe(args.audio, beam_size=1, vad_filter=True)
        text = "".join(s.text for s in segments).strip()
        print(text)
        return 0
    except Exception as e:
        sys.stderr.write(str(e)+"\n")
        return 1

if __name__ == "__main__":
    sys.exit(main())
