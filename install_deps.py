#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
ACE-Codex installer (Windows-friendly, idempotent, split-env)
- Installs Whisper deps into the **venv Python** (Python 3.11)
- Installs Extractor deps into the **system Python** (Python 3.13)
- Skips already-installed packages
- Installs missing Node deps for server/web (no lockfiles), then builds (unless --no-build)
- Optional flags:
    --no-build   : skip building server/web
    --rebuild    : remove node_modules/dist in server/web then reinstall & build
    --upgrade    : upgrade pip/setuptools/wheel in both Pythons first

This aligns with the repo’s runner and the extractor’s imports. 
"""

import os
import sys
import json
import shutil
import subprocess
from pathlib import Path
import platform
import importlib.util

# --------------------------------------------------------------------------------------
# Paths / constants
# --------------------------------------------------------------------------------------
ROOT        = Path(__file__).parent.resolve()
SERVER      = ROOT / "apps" / "server"
WEB         = ROOT / "apps" / "web"
EXTRACT_DIR = ROOT / "apps" / "ragextractor"  # contains main.py and extractor code

IS_WINDOWS  = platform.system().lower().startswith("win")

# --------------------------------------------------------------------------------------
# Detect both Python interpreters (venv for Whisper; system for Extractor)
# --------------------------------------------------------------------------------------
def guess_system_python() -> str:
    # Prefer explicit env, then common Windows paths, then PATH python (but avoid .venv)
    env_py = os.environ.get("EXTRACTOR_PYTHON")
    if env_py and Path(env_py).exists():
        return env_py

    candidates = [
        r"C:\Program Files\Python313\python.exe",
        r"C:\Python313\python.exe",
        r"C:\Program Files\Python312\python.exe",
        r"C:\Python312\python.exe",
        r"C:\Program Files\Python311\python.exe",
        r"C:\Python311\python.exe",
        r"C:\Program Files\Python310\python.exe",
        r"C:\Python310\python.exe",
    ]
    for c in candidates:
        if Path(c).exists():
            return c

    # PATH python as fallback (avoid .venv if possible)
    path_py = shutil.which("python")
    if path_py and ".venv" not in path_py.replace("\\", "/").lower():
        return path_py

    # Final fallback: current python (not ideal for extractor if it’s venv)
    return sys.executable

def guess_venv_python() -> str:
    # Prefer explicit env, then ROOT\.venv, then server\.venv, else PATH/python
    env_py = os.environ.get("PYTHON_BIN")
    if env_py and Path(env_py).exists():
        return env_py

    root_venv = ROOT / ".venv" / "Scripts" / "python.exe"
    if root_venv.exists():
        return str(root_venv)

    server_venv = SERVER / ".venv" / "Scripts" / "python.exe"
    if server_venv.exists():
        return str(server_venv)

    # PATH python is acceptable for Whisper if that is your venv in practice
    return shutil.which("python") or sys.executable

PY_WHISPER   = guess_venv_python()    # Python 3.11 venv (Bisper/Whisper)
PY_EXTRACTOR = guess_system_python()  # System Python 3.13 (Extractor)

# --------------------------------------------------------------------------------------
# Node helpers
# --------------------------------------------------------------------------------------
def npm_bin():
    p = shutil.which("npm.cmd") or shutil.which("npm")
    if not p:
        sys.exit("[ERR] npm not found on PATH. Install Node.js first: https://nodejs.org/")
    return p

def node_bin():
    p = shutil.which("node") or "node"
    try:
        subprocess.check_call([p, "-v"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        sys.exit("[ERR] Node.js not found on PATH. Install from https://nodejs.org/")
    return p

def run(cmd, cwd=None, allow_fail=False, env=None):
    print(f"\n[RUN] {' '.join(cmd)} (cwd={cwd or os.getcwd()})")
    r = subprocess.run(cmd, cwd=cwd, shell=False, env=env)
    if r.returncode != 0 and not allow_fail:
        print(f"[ERR] exit {r.returncode}")
        sys.exit(r.returncode)
    return r.returncode

def rm_lockfiles(folder: Path):
    for name in ("package-lock.json", "pnpm-lock.yaml", "yarn.lock"):
        f = folder / name
        if f.exists():
            try:
                f.unlink()
                print(f"[OK] removed {f}")
            except Exception as e:
                print(f"[WARN] could not remove {f}: {e}")

def node_module_exists(folder: Path, pkg: str) -> bool:
    nm = folder / "node_modules"
    if not nm.exists():
        return False
    if pkg.startswith("@"):
        try:
            scope, name = pkg.split("/", 1)
            return (nm / scope / name).exists()
        except ValueError:
            return False
    return (nm / pkg).exists()

def npm_missing_list(folder: Path, packages):
    return [p for p in packages if not node_module_exists(folder, p)]

def ensure_pkg_json(folder: Path, name: str):
    pkg = folder / "package.json"
    data = {}
    if pkg.exists():
        try:
            data = json.loads(pkg.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data.setdefault("name", name)
    data.setdefault("version", "0.1.0")
    data.setdefault("type", "module")
    scripts = data.setdefault("scripts", {})
    if folder == SERVER:
        scripts.setdefault("build", "tsc -p tsconfig.json")
        scripts.setdefault("start", "node dist/index.js")
    if folder == WEB:
        scripts.setdefault("build", "vite build || react-scripts build")
    pkg.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"[OK] ensured {pkg}")

def write_ts_shims(folder: Path):
    types_dir = folder / "src" / "types"
    types_dir.mkdir(parents=True, exist_ok=True)
    (types_dir / "external.d.ts").write_text(
        "// auto-generated shims\n"
        "declare module 'mammoth' { const x: any; export = x; }\n"
        "declare module 'pdf-parse' { const x: any; export = x; }\n"
        "declare module 'ffmpeg-static' { const path: string; export default path; }\n"
        "declare module 'pdfjs-dist/legacy/build/pdf.js' { const pdfjs: any; export = pdfjs; }\n",
        encoding="utf-8"
    )
    print(f"[OK] wrote TS shims to {types_dir}")

def ensure_tsconfig_server():
    ts = SERVER / "tsconfig.json"
    data = {
        "compilerOptions": {
            "target": "ES2020",
            "module": "ES2022",
            "moduleResolution": "Bundler",
            "rootDir": "src",
            "outDir": "dist",
            "types": ["node"],
            "esModuleInterop": True,
            "allowSyntheticDefaultImports": True,
            "resolveJsonModule": True,
            "skipLibCheck": True,
            "strict": False
        },
        "include": ["src/**/*.ts", "src/types/**/*.d.ts"],
        "exclude": ["dist", "node_modules"]
    }
    ts.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"[OK] ensured tsconfig at {ts}")

# --------------------------------------------------------------------------------------
# Python package maps (used to test install status via importlib)
# --------------------------------------------------------------------------------------
PY_IMPORT_MAP = {
    # Whisper
    "faster-whisper": ["faster_whisper"],
    "ctranslate2": ["ctranslate2"],
    "pyinstaller": ["PyInstaller", "pyinstaller"],
    # Extractor core (matches main.py)
    "fastapi": ["fastapi"],
    "uvicorn[standard]": ["uvicorn"],
    "pdfplumber": ["pdfplumber"],
    "pypdfium2": ["pypdfium2"],
    "opencv-python": ["cv2"],
    "pytesseract": ["pytesseract"],
    "Pillow": ["PIL"],
    "trafilatura": ["trafilatura"],
    "python-docx": ["docx"],
    "python-pptx": ["pptx"],
    "openpyxl": ["openpyxl"],
    "odfpy": ["odf"],
    "numpy": ["numpy"],
    # Priority optional
    "PyMuPDF": ["fitz"],
    "camelot-py[cv]": ["camelot"],
    "tabula-py": ["tabula"],
    # Optional extras
    "paddleocr": ["paddleocr"],
    "layoutparser": ["layoutparser"],
    "pdf2image": ["pdf2image"],
    "scikit-image": ["skimage"],
    "easyocr": ["easyocr"],
}

def _is_installed_by_import(python_exe: str, pkg_name: str) -> bool:
    """
    Try import check under the target interpreter.
    Handles extras/version spec by stripping bracket/version for import module probe.
    """
    base = pkg_name.split(">=")[0].split("==")[0]
    base = base.split("[")[0]
    mods = PY_IMPORT_MAP.get(base, [base])
    code = (
        "import importlib.util,sys;"
        "mods=" + repr(mods) + ";"
        "sys.exit(0 if any(importlib.util.find_spec(m) for m in mods) else 1)"
    )
    try:
        return subprocess.call([python_exe, "-c", code]) == 0
    except Exception:
        return False

def pip_install(python_exe: str, pkgs: list, upgrade: bool = False, allow_fail: bool = False):
    if not pkgs:
        return
    cmd = [python_exe, "-m", "pip", "install"]
    if upgrade:
        cmd += ["--upgrade"]
    cmd += pkgs
    print(f"[PIP] {python_exe} :: installing {pkgs}")
    run(cmd, allow_fail=allow_fail)

def ensure_pyset(python_exe: str, pkgs: list, label: str, upgrade_flag: bool = False, strict=True):
    missing = [p for p in pkgs if not _is_installed_by_import(python_exe, p)]
    if not missing:
        print(f"[SKIP] {label} already satisfied for {python_exe}")
        return
    print(f"[STEP] Installing missing {label} into {python_exe}: {missing}")
    pip_install(python_exe, missing, upgrade=upgrade_flag, allow_fail=not strict)

# --------------------------------------------------------------------------------------
# Package lists (split)
# --------------------------------------------------------------------------------------
WHISPER_PKGS = [
    "faster-whisper",
    "ctranslate2",
    "pyinstaller",
]

EXTRACTOR_CORE = [
    "fastapi",
    "uvicorn[standard]",
    "pdfplumber",
    "pypdfium2",
    "opencv-python",
    "pytesseract",
    "Pillow",
    "trafilatura",
    "python-docx",
    "python-pptx",
    "openpyxl",
    "odfpy",
    "numpy",
]

EXTRACTOR_PRIORITY = [
    "PyMuPDF",
    "tabula-py",
    "camelot-py[cv]",
]

EXTRACTOR_OPTIONAL = [
    "paddleocr",
    "layoutparser",
    "pdf2image",
    "scikit-image",
    "easyocr",
]

# --------------------------------------------------------------------------------------
# System dependency hints (Windows)
# --------------------------------------------------------------------------------------
def check_system_deps_windows():
    missing = []
    if not (shutil.which("tesseract") or shutil.which("tesseract.exe")):
        missing.append("Tesseract (OCR)")
    gs_names = ["gs", "gswin64c", "gswin32c"]
    if not any(shutil.which(n) for n in gs_names):
        missing.append("Ghostscript (Camelot)")
    if not (shutil.which("java") or shutil.which("java.exe")):
        missing.append("Java (Tabula)")
    if missing:
        print("\n[INFO] Missing system deps for advanced features:")
        for m in missing:
            print(f"  - {m}")
        print("They are optional; basic extraction works without them.")

# --------------------------------------------------------------------------------------
# Build helpers
# --------------------------------------------------------------------------------------
SERVER_RUNTIME = [
    "fastify", "@fastify/cors", "@fastify/multipart", "@fastify/static",
    "pdf-parse", "mammoth", "pdfjs-dist", "ffmpeg-static", "undici"
]
SERVER_DEV = ["typescript", "@types/node"]

WEB_RUNTIME = ["react-markdown", "remark-gfm"]
WEB_DEV     = ["vite", "@vitejs/plugin-react", "react", "react-dom", "typescript"]

def build_typescript_and_web(npm):
    # Ensure configs
    ensure_pkg_json(SERVER, "@ace-codex/server")
    write_ts_shims(SERVER)
    ensure_tsconfig_server()
    ensure_pkg_json(WEB, "@ace-codex/web")
    write_ts_shims(WEB)

    # Optional clean
    if "--rebuild" in sys.argv:
        print("[STEP] Rebuilding server/web…")
        for folder in (SERVER, WEB):
            for d in ("node_modules", "dist"):
                p = folder / d
                if p.exists():
                    shutil.rmtree(p, ignore_errors=True)
                    print(f"[OK] removed {p}")

    # Install missing server packages
    miss_srv = npm_missing_list(SERVER, SERVER_RUNTIME)
    if miss_srv:
        print(f"[STEP] Installing missing server runtime: {miss_srv}")
        rm_lockfiles(SERVER)
        run([npm, "install", "--no-package-lock", *miss_srv], cwd=SERVER)
    else:
        print("[SKIP] Server runtime present")

    miss_srv_dev = npm_missing_list(SERVER, SERVER_DEV)
    if miss_srv_dev:
        print(f"[STEP] Installing missing server dev: {miss_srv_dev}")
        rm_lockfiles(SERVER)
        run([npm, "install", "--no-package-lock", "-D", *miss_srv_dev], cwd=SERVER)
    else:
        print("[SKIP] Server dev present")

    if not (SERVER / "node_modules").exists():
        print("[STEP] Installing server package.json deps")
        run([npm, "install", "--no-package-lock"], cwd=SERVER)

    # Install missing web packages
    miss_web = npm_missing_list(WEB, WEB_RUNTIME)
    if miss_web:
        print(f"[STEP] Installing missing web runtime: {miss_web}")
        rm_lockfiles(WEB)
        run([npm, "install", "--no-package-lock", *miss_web], cwd=WEB)
    else:
        print("[SKIP] Web runtime present")

    miss_web_dev = npm_missing_list(WEB, WEB_DEV)
    if miss_web_dev:
        print(f"[STEP] Installing missing web dev: {miss_web_dev}")
        rm_lockfiles(WEB)
        run([npm, "install", "--no-package-lock", "-D", *miss_web_dev], cwd=WEB)
    else:
        print("[SKIP] Web dev present")

    if not (WEB / "node_modules").exists():
        print("[STEP] Installing web package.json deps")
        run([npm, "install", "--no-package-lock"], cwd=WEB)

    if "--no-build" not in sys.argv:
        print("\n[STEP] Building server + web…")
        run([npm, "run", "build"], cwd=SERVER)
        run([npm, "run", "build"], cwd=WEB)
        print("[OK] Build complete.")
    else:
        print("\n[STEP] Skipping build (per --no-build)")

# --------------------------------------------------------------------------------------
# Main flow
# --------------------------------------------------------------------------------------
def main():
    print("[STEP] Tool versions")
    npm = npm_bin()
    node_bin()
    run([PY_WHISPER, "-V"])
    run([PY_EXTRACTOR, "-V"])
    run([npm, "-v"])

    if IS_WINDOWS:
        check_system_deps_windows()

    # Optional: upgrade pip/wheel in BOTH interpreters
    if "--upgrade" in sys.argv:
        print("[STEP] Upgrading pip/setuptools/wheel (Whisper venv)…")
        run([PY_WHISPER, "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"])
        print("[STEP] Upgrading pip/setuptools/wheel (Extractor system)…")
        run([PY_EXTRACTOR, "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"])
    else:
        print("[SKIP] No pip upgrade (use --upgrade to force).")

    # Whisper deps -> venv Python
    print(f"\n[TARGET] Whisper (venv): {PY_WHISPER}")
    ensure_pyset(PY_WHISPER, WHISPER_PKGS, "Whisper runtime", upgrade_flag=False, strict=True)

    # Extractor deps -> system Python
    print(f"\n[TARGET] Extractor (system): {PY_EXTRACTOR}")
    ensure_pyset(PY_EXTRACTOR, EXTRACTOR_CORE, "Extractor core", upgrade_flag=False, strict=True)
    # Priority optional (warn on failure, don't abort)
    ensure_pyset(PY_EXTRACTOR, EXTRACTOR_PRIORITY, "Extractor priority optional", upgrade_flag=False, strict=False)
    # Best-effort optional (ignore failures)
    missing_opt = [p for p in EXTRACTOR_OPTIONAL if not _is_installed_by_import(PY_EXTRACTOR, p)]
    if missing_opt:
        print(f"[STEP] Attempting optional extras (best-effort): {missing_opt}")
        pip_install(PY_EXTRACTOR, missing_opt, upgrade=False, allow_fail=True)
    else:
        print("[SKIP] Optional extras already present")

    # Node: server/web install + build
    build_typescript_and_web(npm)

    # Final report
    print("\n[DONE] Installation finished.")
    print(f" - Whisper Python : {PY_WHISPER}")
    print(f" - Extractor Python: {PY_EXTRACTOR}")
    print(" - To run:  python run.py")

if __name__ == "__main__":
    main()
