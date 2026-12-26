import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv


def main():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    load_dotenv()
    processes = []
    try:
        backend = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.backend.api:app",
                "--host",
                "127.0.0.1",
                "--port",
                "9999",
                "--no-access-log",
            ]
        )
        processes.append(backend)
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if backend.poll() is not None:
                return 1
            try:
                if httpx.get("http://127.0.0.1:9999/healthz", timeout=1).is_success:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        else:
            raise SystemExit("Backend startup timed out.")
        host = "0.0.0.0" if os.getenv("ENVIRONMENT") == "production" else "127.0.0.1"
        processes.append(
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "streamlit",
                    "run",
                    "app/frontend/ui.py",
                    "--server.address",
                    host,
                    "--server.port",
                    "8501",
                    "--server.headless",
                    "true",
                    "--browser.gatherUsageStats",
                    "false",
                ]
            )
        )
        while all(process.poll() is None for process in processes):
            time.sleep(0.5)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    import signal

    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(main())
