#!/usr/bin/env python
# -*- coding: utf-8 -*-

import os
import sys
import time
import shutil
import webbrowser
import subprocess
import socket
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError

# =============================================================================
# Paths
# =============================================================================
ROOT         = Path(__file__).parent.resolve()
SERVER_DIR   = ROOT / "apps" / "server"
WEB_DIR      = ROOT / "apps" / "web"
EXTRACT_DIR  = ROOT / "apps" / "ragextractor"
EXTRACT_MAIN = EXTRACT_DIR / "main.py"

# =============================================================================
# Host/Port configuration
# =============================================================================
SERVER_HOST      = os.environ.get("SERVER_HOST", "127.0.0.1")
SERVER_PORT      = int(os.environ.get("PORT", "8787"))       # preferred Node port
EXTRACTOR_HOST   = os.environ.get("EXTRACTOR_HOST", "127.0.0.1")
EXTRACTOR_PORT   = int(os.environ.get("EXTRACTOR_PORT", "8001"))

EXTRACTOR_URL    = f"http://{EXTRACTOR_HOST}:{EXTRACTOR_PORT}"
HEALTH_URL       = f"{EXTRACTOR_URL}/health"
OLLAMA_URL       = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")

# CUDA/cuDNN DLL hints for Windows — prepended to PATH for child procs
CUDA_HINTS = [
    r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.6\bin",
    r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.5\bin",
    r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.4\bin",
    r"C:\Program Files\NVIDIA\CUDNN\v9.13\bin\12.9",
    r"C:\Program Files\NVIDIA\CUDNN\v9\bin",
    r"C:\Program Files\NVIDIA\CUDNN\v8\bin",
]

# =============================================================================
# Helpers
# =============================================================================
def ensure_cuda_on_path(env: dict) -> None:
    """Prepend CUDA/cuDNN folders to PATH if present."""
    path = env.get("PATH", "")
    parts = path.split(os.pathsep) if path else []
    changed = False
    for p in CUDA_HINTS:
        if os.path.isdir(p) and p not in parts:
            parts.insert(0, p)
            changed = True
    if changed:
        env["PATH"] = os.pathsep.join(parts)

def which(cmd: str, alt: str = None) -> str:
    path = shutil.which(cmd)
    return path or alt or cmd

def node_path() -> str:
    return which("node")

def npm_path() -> str:
    # Prefer npm.cmd on Windows
    return which("npm.cmd", which("npm"))

def run(cmd, cwd=None, env=None, allow_fail=False):
    print(f"\n[RUN] {' '.join(cmd)} (cwd={cwd or os.getcwd()})")
    r = subprocess.run(cmd, cwd=cwd, env=env, shell=False)
    if r.returncode != 0 and not allow_fail:
        sys.exit(r.returncode)
    return r.returncode

def spawn(cmd, cwd=None, env=None):
    print(f"\n[SPAWN] {' '.join(cmd)} (cwd={cwd or os.getcwd()})")
    return subprocess.Popen(
        cmd, cwd=cwd, env=env, shell=False,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )

def http_ok(url: str, timeout: float = 1.5) -> bool:
    try:
        req = Request(url, headers={"User-Agent": "ace-codex-runner"})
        with urlopen(req, timeout=timeout) as r:
            status = getattr(r, "status", 200)
            return 200 <= status < 300
    except (URLError, HTTPError, TimeoutError, Exception):
        return False

def can_bind(host: str, port: int) -> bool:
    """Return True if we can bind to (host, port) in this process."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, port))
            return True
    except OSError:
        return False

def pick_free_port(host: str, preferred_port: int, tries: int = 20) -> int:
    """
    Return a port we can bind to.
    Try preferred_port, then preferred_port+1 ... up to tries.
    If all busy, ask OS for any free port.
    """
    for i in range(tries):
        cand = preferred_port + i
        if can_bind(host, cand):
            return cand
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]

def resolve_python() -> str:
    """
    Resolve venv Python (for Whisper).
    Priority:
      1) $PYTHON_BIN
      2) activated venv under ROOT
      3) ROOT\.venv\Scripts\python.exe
      4) apps\server\.venv\Scripts\python.exe
      5) sys.executable
    """
    env_py = os.environ.get("PYTHON_BIN")
    if env_py and Path(env_py).exists():
        return env_py

    exe = Path(sys.executable)
    if "/.venv/" in str(exe).replace("\\", "/") and ROOT in exe.resolve().parents:
        return str(exe)

    cand1 = ROOT / ".venv" / "Scripts" / "python.exe"
    cand2 = SERVER_DIR / ".venv" / "Scripts" / "python.exe"
    if cand1.exists():
        return str(cand1)
    if cand2.exists():
        return str(cand2)
    return sys.executable

def resolve_extractor_python() -> str:
    """
    Prefer system Python for extractor (PyMuPDF + FastAPI + pytesseract).
    Falls back to env or PATH if needed.
    """
    preferreds = [
        Path(r"C:\Program Files\Python313\python.exe"),
        Path(r"C:\Program Files\Python311\python.exe"),
        Path(r"C:\Python313\python.exe"),
        Path(r"C:\Python311\python.exe"),
    ]
    for p in preferreds:
        if p.exists():
            return str(p)

    env_extractor_py = os.environ.get("EXTRACTOR_PYTHON")
    if env_extractor_py and Path(env_extractor_py).exists():
        return env_extractor_py

    if os.name == "nt":
        system_python = shutil.which("python")
        if system_python and ".venv" not in system_python.replace("\\", "/").lower():
            return system_python

        system_pythons = [
            r"C:\Python312\python.exe",
            r"C:\Python310\python.exe",
            r"C:\Python39\python.exe",
            r"C:\Program Files\Python312\python.exe",
            r"C:\Program Files\Python310\python.exe",
            r"C:\Program Files\Python39\python.exe",
        ]
        for py_path in system_pythons:
            if Path(py_path).exists():
                return py_path
    else:
        sp = shutil.which("python3")
        if sp and ".venv" not in sp.replace("\\", "/").lower():
            return sp
        sp = shutil.which("python")
        if sp and ".venv" not in sp.replace("\\", "/").lower():
            return sp

    print("[WARNING] No system Python found for extractor, using venv Python")
    return resolve_python()

# Resolve Python paths
PY = resolve_python()                        # venv Python for Whisper
EXTRACTOR_PY = resolve_extractor_python()    # system Python for extractor

# Make available to Node/env
os.environ["PYTHON_BIN"] = PY
os.environ["EXTRACTOR_PYTHON"] = EXTRACTOR_PY

# Whisper defaults — Node passes these to the python wrapper
os.environ.setdefault("WHISPER_DEVICE",  "cuda")
os.environ.setdefault("WHISPER_COMPUTE", "auto")
os.environ.setdefault("WHISPER_MODEL",   "auto")
os.environ.setdefault("WHISPER_DIAG_VISIBLE", "0")
os.environ.setdefault("WHISPER_CLEAN_RESPONSE", "1")

# =============================================================================
# Dependency checking for extractor (system Python)
# =============================================================================
def check_critical_dependencies():
    print("[INFO] Checking Python dependencies for extractor...")
    missing_deps = []
    critical_deps = {
        "fastapi": "FastAPI",
        "uvicorn": "Uvicorn",
        "pandas": "Pandas",
        "fitz": "PyMuPDF",
    }
    for module_name, display_name in critical_deps.items():
        try:
            result = subprocess.run(
                [EXTRACTOR_PY, "-c", f"import {module_name}"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                print(f"  ✓ {display_name}")
            else:
                print(f"  ✗ {display_name}")
                missing_deps.append(display_name)
        except Exception as e:
            print(f"  ✗ {display_name} (check failed: {e})")
            missing_deps.append(display_name)
    return missing_deps

# =============================================================================
# Build (offline)
# =============================================================================
def build_typescript_offline():
    run([node_path(), "-v"], cwd=str(ROOT))
    run([npm_path(), "-v"], cwd=str(ROOT))
    if SERVER_DIR.exists():
        run([npm_path(), "run", "build"], cwd=str(SERVER_DIR))
    if WEB_DIR.exists():
        run([npm_path(), "run", "build"], cwd=str(WEB_DIR), allow_fail=True)

# =============================================================================
# Extractor start — SYSTEM PYTHON (OCR + TABLES ENABLED)
# =============================================================================
def start_extractor():
    if not EXTRACT_MAIN.exists():
        print(f"[INFO] Extractor entry not found: {EXTRACT_MAIN} — skipping.")
        return None

    env = os.environ.copy()

    # --- OCR & tables: ENABLED for extractor ---
    env.setdefault("OCR_LANG", "eng")
    env.setdefault("RAG_ENABLE_OCR", "1")
    env.setdefault("RAG_ENABLE_TABLES", "1")

    # Use Tesseract OCR (Paddle optional; keep off unless installed)
    env.setdefault("USE_PADDLE", "0")
    env.setdefault("LAYOUTPARSER_ENABLE", "0")

    # Tesseract traineddata — adjust if installed elsewhere
    env.setdefault("TESSDATA_PREFIX", r"C:\Program Files\Tesseract-OCR\tessdata")

    # General toggles
    env.setdefault("DEBUG_MODE", "0")
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")

    ensure_cuda_on_path(env)

    print("[INFO] Starting extractor...")
    print(f"[INFO] Python: {EXTRACTOR_PY}")
    print(f"[INFO] Working dir: {EXTRACT_DIR}")
    print(f"[INFO] Main script: {EXTRACT_MAIN}")
    print("[INFO] Attempting direct execution...")

    # Method 1: direct run (python main.py)
    direct_cmd = [EXTRACTOR_PY, "main.py"]
    proc = spawn(direct_cmd, cwd=str(EXTRACT_DIR), env=env)

    print(f"[INFO] Waiting for extractor health at {HEALTH_URL} ...")
    startup_output = []
    start = time.time()
    timeout_direct = 25.0

    while time.time() - start < timeout_direct:
        if proc.stdout:
            line = proc.stdout.readline()
            if line:
                line = line.rstrip()
                startup_output.append(line)
                print(f"[EXTRACTOR] {line}")

        if proc.poll() is not None:
            print(f"[ERROR] Extractor exited with code {proc.returncode}")
            if startup_output:
                print("[ERROR] Last output lines:")
                for t in startup_output[-20:]:
                    print("  " + t)
            break

        if http_ok(HEALTH_URL, timeout=1.5):
            print("[SUCCESS] Extractor is healthy and ready!")
            return proc

        time.sleep(0.2)

    # Fallback: uvicorn
    try:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass

    print(f"[INFO] Falling back to uvicorn (0.0.0.0:{EXTRACTOR_PORT})...")
    uvicorn_cmd = [
        EXTRACTOR_PY, "-m", "uvicorn", "main:app",
        "--host", "0.0.0.0",
        "--port", str(EXTRACTOR_PORT),
        "--workers", "1",
    ]
    proc2 = spawn(uvicorn_cmd, cwd=str(EXTRACT_DIR), env=env)

    start2 = time.time()
    timeout_uvicorn = 45.0

    while time.time() - start2 < timeout_uvicorn:
        if proc2.stdout:
            line = proc2.stdout.readline()
            if line:
                print(f"[EXTRACTOR] {line.rstrip()}")

        if proc2.poll() is not None:
            print(f"[ERROR] Extractor (uvicorn) exited with code {proc2.returncode}")
            return None

        if http_ok(HEALTH_URL, timeout=1.5):
            print("[SUCCESS] Extractor is healthy (uvicorn fallback).")
            return proc2

        time.sleep(0.2)

    print("[ERROR] Extractor failed to become healthy in time (uvicorn fallback).")
    try:
        if proc2.poll() is None:
            proc2.terminate()
            proc2.wait(timeout=5)
    except Exception:
        try:
            proc2.kill()
        except Exception:
            pass
    return None

# =============================================================================
# Server start — Node backend (Whisper uses venv Python via PYTHON_BIN)
# =============================================================================
def start_server():
    env = os.environ.copy()

    # --- OCR & tables: ENABLED for server/UI (so the table viewer shows up) ---
    env.setdefault("OCR_LANG", "eng")
    env["RAG_ENABLE_OCR"]    = "1"
    env["RAG_ENABLE_TABLES"] = "1"

    env.setdefault("HOST", SERVER_HOST)
    env.setdefault("PORT", str(SERVER_PORT))
    env.setdefault("OLLAMA_URL", OLLAMA_URL)
    env.setdefault("EXTRACTOR_URL", EXTRACTOR_URL)
    env.setdefault("WHISPER_DIAG_VISIBLE", "0")
    env.setdefault("WHISPER_CLEAN_RESPONSE", "1")

    ensure_cuda_on_path(env)

    # Auto-pick a free port if preferred is busy
    preferred = int(env["PORT"])
    chosen = pick_free_port(env["HOST"], preferred)
    if chosen != preferred:
        print(f"[INFO] Port {preferred} is busy, switching to {chosen}")
        env["PORT"] = str(chosen)

    dist_index = SERVER_DIR / "dist" / "index.js"
    if not dist_index.exists():
        print(f"[ERR] Build output missing: {dist_index}")
        sys.exit(1)

    url = f"http://{env['HOST']}:{env['PORT']}"
    print(f"[INFO] Using Python (venv): {env.get('PYTHON_BIN')}")
    print(f"[INFO] Server URL:   {url}")
    print(f"[INFO] Extractor:    {env.get('EXTRACTOR_URL')}")

    try:
        webbrowser.open(url)
    except Exception:
        pass

    # Run Node (blocks until server exits)
    run([node_path(), str(dist_index)], cwd=str(SERVER_DIR), env=env)

# =============================================================================
# Main
# =============================================================================
def main():
    print("[INFO] ACE-Codex runner — OFFLINE build & run")
    print(f"[INFO] Main Python (venv for Whisper): {PY}")
    print(f"[INFO] Extractor Python (system): {EXTRACTOR_PY}")
    print(f"[INFO] Server host/port:    {SERVER_HOST}:{SERVER_PORT}")
    print(f"[INFO] Extractor host/port: {EXTRACTOR_HOST}:{EXTRACTOR_PORT}")

    missing_deps = check_critical_dependencies()
    if missing_deps:
        print("\n[WARNING] Extractor dependencies missing: " + ", ".join(missing_deps))
        print("Install to system Python, e.g.:")
        print("  py -3.13 -m pip install fastapi uvicorn[standard] pandas PyMuPDF")
        try:
            resp = input("\nContinue anyway? [y/N]: ")
            if resp.lower().strip() not in ("y", "yes"):
                print("[INFO] Exiting.")
                return
        except KeyboardInterrupt:
            print("\n[INFO] Interrupted.")
            return

    print("\n[STEP] Build TypeScript (offline) …")
    build_typescript_offline()

    print("\n[STEP] Start extractor …")
    extractor_proc = start_extractor()

    if extractor_proc is None:
        print("\n[WARNING] Extractor failed to start.")
        print("[INFO] Server will run with limited functionality (no OCR/tables).")
        try:
            resp = input("Continue without extractor? [y/N]: ")
            if resp.lower().strip() not in ("y", "yes"):
                print("[INFO] Exiting.")
                return
        except KeyboardInterrupt:
            print("\n[INFO] Interrupted.")
            return

    try:
        print("\n[STEP] Start server …")
        start_server()
    except KeyboardInterrupt:
        print("\n[INFO] Shutting down…")
    finally:
        if extractor_proc and extractor_proc.poll() is None:
            print("\n[INFO] Stopping extractor …")
            try:
                extractor_proc.terminate()
                extractor_proc.wait(timeout=5)
            except Exception:
                try:
                    extractor_proc.kill()
                except Exception:
                    pass

if __name__ == "__main__":
    main()
