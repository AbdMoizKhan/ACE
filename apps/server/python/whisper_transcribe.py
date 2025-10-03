#!/usr/bin/env python3
import argparse, json, os, sys, tempfile, wave, struct
from typing import Optional, Tuple
from faster_whisper import WhisperModel

# --- clean output toggle -----------------------------------------------------
def _truthy(v: str | None) -> bool:
    if not v: return False
    return v.strip().lower() in ("1", "true", "yes")

ENV_CLEAN = _truthy(os.getenv("WHISPER_CLEAN_RESPONSE"))

# --- GPU VRAM detection (pynvml) ---------------------------------------------
def get_best_gpu_total_mem_gb() -> float:
    """
    Returns the largest total VRAM (in GB) across visible CUDA GPUs.
    Returns 0.0 if CUDA is unavailable or on any detection error.
    """
    try:
        import pynvml
        pynvml.nvmlInit()
        count = pynvml.nvmlDeviceGetCount()
        if count == 0:
            pynvml.nvmlShutdown()
            return 0.0
        best = 0
        for i in range(count):
            h = pynvml.nvmlDeviceGetHandleByIndex(i)
            info = pynvml.nvmlDeviceGetMemoryInfo(h)
            best = max(best, info.total)
        pynvml.nvmlShutdown()
        return best / (1024**3)
    except Exception:
        return 0.0

def pick_model_by_vram(threshold_gb: float = 16.0, override: Optional[str] = None) -> str:
    """
    If override is set (env/flag), return it.
    Else choose 'medium' when best GPU >= threshold_gb, else 'small'.
    """
    if override:
        return override
    vram_gb = get_best_gpu_total_mem_gb()
    return "medium" if vram_gb >= threshold_gb else "small"

def pick_compute_type(vram_gb: float) -> str:
    """
    Conservative compute selection for speed and memory.
    """
    # int8 mixed precision is fast and memory efficient on RTX
    if vram_gb >= 8:
        return "int8_float16"
    # if very tight memory, allow int8_float32 (slower but safer on VRAM)
    return "int8_float32"

# --- small helper: create a 1s silence wav for diag --------------------------
def write_silence_wav(seconds: float = 1.0, sr: int = 16000, fn: Optional[str] = None) -> str:
    n = int(seconds * sr)
    data = b"".join(struct.pack("<h", 0) for _ in range(n))
    if not fn:
        fd, path = tempfile.mkstemp(prefix="whisper-silence-", suffix=".wav")
        os.close(fd)
        fn = path
    with wave.open(fn, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data)
    return fn

# --- model loader -------------------------------------------------------------
def load_model_auto(model_name: str, device_pref: str, compute_type: str, cpu_threads: int) -> Tuple[WhisperModel, str]:
    """
    Create a WhisperModel with desired device & compute_type.
    Returns (model, actual_device_used)
    """
    def _try(device: str):
        return WhisperModel(
            model_name,
            device=device,
            compute_type=compute_type,
            cpu_threads=cpu_threads if cpu_threads > 0 else 0,
            num_workers=1,
        )
    if device_pref == "cuda":
        return _try("cuda"), "cuda"
    if device_pref == "cpu":
        return _try("cpu"), "cpu"
    # auto: prefer GPU then CPU
    try:
        return _try("cuda"), "cuda"
    except Exception:
        return _try("cpu"), "cpu"

# --- main --------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?", help="audio file path")
    ap.add_argument("--model", default=os.getenv("WHISPER_MODEL", "auto"), help="'auto' uses VRAM rule")
    ap.add_argument("--device", default=os.getenv("WHISPER_DEVICE", "auto"), choices=["auto", "cuda", "cpu"])
    ap.add_argument("--compute", default=os.getenv("WHISPER_COMPUTE", "auto"), help="'auto' chooses by VRAM")
    ap.add_argument("--cpu-threads", type=int, default=int(os.getenv("WHISPER_CPU_THREADS", "0")))
    ap.add_argument("--beam", type=int, default=int(os.getenv("WHISPER_BEAM", "1")))
    ap.add_argument("--temperature", type=float, default=float(os.getenv("WHISPER_TEMPERATURE", "0.0")))
    ap.add_argument("--vad", action="store_true", default=True)
    ap.add_argument("--no-vad", action="store_true")
    ap.add_argument("--threshold-gb", type=float, default=float(os.getenv("WHISPER_VRAM_THRESHOLD_GB", "16")))
    ap.add_argument("--diag", action="store_true", help="print environment & exit")
    ap.add_argument("--diag-run", action="store_true", help="run a 1s silence pass")
    ap.add_argument("--clean", action="store_true", default=False, help="print only text on stdout")
    args = ap.parse_args()
    if args.no_vad: args.vad = False

    # Decide model by VRAM if requested
    override_model = None if args.model == "auto" else args.model
    best_vram = get_best_gpu_total_mem_gb()
    chosen_model = pick_model_by_vram(args.threshold_gb, override_model)
    if args.compute == "auto":
        chosen_compute = pick_compute_type(best_vram)
    else:
        chosen_compute = args.compute

    # Load model
    try:
        model, actual_device = load_model_auto(
            chosen_model, args.device, chosen_compute, args.cpu_threads
        )
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"load failed: {e}"}))
        sys.exit(1)

    # Diagnostics
    if args.diag:
        print(json.dumps({
            "ok": True,
            "chosen_model": chosen_model,
            "device": actual_device,
            "compute": chosen_compute,
            "best_vram_gb": round(best_vram, 2)
        }))
        return

    if args.diag_run:
        fn = write_silence_wav()
        try:
            segments, info = model.transcribe(fn, beam_size=1, temperature=0.0, vad_filter=False)
            text = " ".join(s.text.strip() for s in segments if s.text)
            print(json.dumps({
                "ok": True,
                "chosen_model": chosen_model,
                "device": actual_device,
                "compute": chosen_compute,
                "best_vram_gb": round(best_vram, 2),
                "language": getattr(info, "language", None),
                "text": text
            }))
        finally:
            try: os.remove(fn)
            except Exception: pass
        return

    # Normal transcribe
    if not args.file:
        print(json.dumps({"ok": False, "error": "no input audio file"})); sys.exit(1)

    try:
        segments, info = model.transcribe(
            args.file,
            beam_size=args.beam,
            temperature=args.temperature,
            vad_filter=args.vad,
            word_timestamps=False
        )
        text = " ".join(s.text.strip() for s in segments if s.text)

        # Clean output path
        if args.clean or ENV_CLEAN:
            print(text.strip())
            return

        print(json.dumps({
            "ok": True,
            "text": text,
            "chosen_model": chosen_model,
            "device": actual_device,
            "compute": chosen_compute,
            "best_vram_gb": round(best_vram, 2),
            "language": getattr(info, "language", None)
        }))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)})); sys.exit(1)

if __name__ == "__main__":
    main()
