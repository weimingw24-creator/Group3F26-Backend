#!/usr/bin/env python3
"""Run the whole DriverPulse stack locally with one command (PBI #34).

    python scripts/run_stack.py            # API + Expo app (press w / i / a / scan QR)
    python scripts/run_stack.py --web      # API + app opened straight in the browser
    python scripts/run_stack.py --api-only # just the API

What it does:
  1. installs backend requirements if FastAPI/uvicorn are missing
  2. starts the API (uvicorn app.main:app) and waits for /health
  3. finds the frontend repo (sibling folder "-Group3F26-Frontend", or --frontend PATH),
     runs `npm install` the first time, then `npx expo start` pointed at the API
  4. Ctrl+C stops both

MongoDB is optional: with MONGODB_URI unset or unreachable the API falls back to
in-memory storage (data is lost on restart). Works on macOS, Linux and Windows.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
FRONTEND_NAMES = ("-Group3F26-Frontend", "Group3F26-Frontend", "-group3f26-frontend", "group3f26-frontend")
IS_WINDOWS = os.name == "nt"


def log(msg: str) -> None:
    print(f"[run_stack] {msg}", flush=True)


def lan_ip() -> str:
    """Best guess at this computer's LAN address, so a phone running Expo Go can reach the API."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def ensure_backend_deps() -> None:
    try:
        import fastapi  # noqa: F401
        import uvicorn  # noqa: F401
    except ImportError:
        log("Installing backend requirements…")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", str(BACKEND_DIR / "requirements.txt")])


def find_frontend(explicit: str | None) -> Path | None:
    candidates = [Path(explicit).expanduser()] if explicit else [BACKEND_DIR.parent / n for n in FRONTEND_NAMES]
    for path in candidates:
        if (path / "package.json").is_file():
            return path.resolve()
    return None


def wait_for_api(url: str, proc: subprocess.Popen, timeout: float = 60.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(0.5)
    return False


def start(cmd: list[str], cwd: Path, env: dict[str, str]) -> subprocess.Popen:
    kwargs: dict = {"cwd": str(cwd), "env": env}
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def stop(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
        else:
            os.killpg(proc.pid, signal.SIGINT)
        proc.wait(timeout=8)
    except Exception:
        proc.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the DriverPulse API and Expo app together.")
    parser.add_argument("--port", type=int, default=int(os.getenv("APP_PORT", "8000")), help="API port (default 8000)")
    parser.add_argument("--frontend", help="path to the frontend repo (default: sibling -Group3F26-Frontend)")
    parser.add_argument("--web", action="store_true", help="open the app in the browser instead of the Expo menu")
    parser.add_argument("--api-only", action="store_true", help="start only the API")
    parser.add_argument("--host", default="0.0.0.0", help="API bind address (0.0.0.0 so phones on Wi-Fi can reach it)")
    args = parser.parse_args()

    # Ctrl+C (and a plain `kill`) should always stop both servers cleanly,
    # even when this script was launched from another tool or in the background.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))

    if not port_free(args.port):
        log(f"Port {args.port} is already in use. Stop the other server or pass --port.")
        return 1

    ensure_backend_deps()
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")

    api = start(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", args.host, "--port", str(args.port)],
        BACKEND_DIR,
        env,
    )
    app = None
    try:
        local_url = f"http://127.0.0.1:{args.port}"
        if not wait_for_api(local_url, api):
            log("The API did not start. See the error above.")
            return 1
        log(f"API ready: {local_url}  (docs: {local_url}/docs)")

        if not args.api_only:
            frontend = find_frontend(args.frontend)
            npm = shutil.which("npm")
            if frontend is None:
                log("Frontend repo not found next to this one; running the API only.")
                log("Clone -Group3F26-Frontend beside Group3F26-Backend, or pass --frontend PATH.")
            elif npm is None:
                log("Node.js/npm not found; running the API only. Install Node 20+ to run the app.")
            else:
                npx = shutil.which("npx") or "npx"
                if not (frontend / "node_modules").is_dir():
                    log("Installing frontend packages (first run only)…")
                    subprocess.check_call([npm, "install"], cwd=str(frontend))
                api_url = f"http://localhost:{args.port}" if args.web else f"http://{lan_ip()}:{args.port}"
                app_env = dict(env, EXPO_PUBLIC_API_URL=api_url)
                cmd = [npx, "expo", "start"] + (["--web"] if args.web else [])
                log(f"Starting the app from {frontend} (API_URL={api_url})")
                app = start(cmd, frontend, app_env)

        log("Running. Press Ctrl+C to stop everything.")
        while True:
            if api.poll() is not None:
                log("The API stopped.")
                return api.returncode or 1
            if app is not None and app.poll() is not None:
                log("The app stopped; the API is still running. Press Ctrl+C to quit.")
                app = None
            time.sleep(1)
    except KeyboardInterrupt:
        log("Stopping…")
        return 0
    finally:
        stop(app)
        stop(api)


if __name__ == "__main__":
    sys.exit(main())
