import argparse
from pathlib import Path
import socket
import threading
import webbrowser
import uvicorn
from .config import Settings
from .main import create_app

def main():
    parser = argparse.ArgumentParser(description="CyberLife local Mock service")
    parser.add_argument("--ui", action="store_true", help="Serve the built frontend on the API origin")
    parser.add_argument("--open-browser", action="store_true", help="Open the browser after successful startup")
    args = parser.parse_args()
    if args.open_browser and not args.ui:
        parser.error("--open-browser requires --ui")
    cfg = Settings.load()
    ui = Path(__file__).resolve().parents[2] / "frontend" / "dist-v3" if args.ui else None
    app = create_app(cfg, ui_dir=ui)
    url = f"http://127.0.0.1:{cfg.port}/"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cfg.port,
                                            workers=1, access_log=False, timeout_graceful_shutdown=5))
    finished = threading.Event()

    def open_when_ready():
        while not finished.wait(0.1):
            if server.started and not server.should_exit:
                try:
                    if not webbrowser.open(url + "?mode=local"):
                        print(f"Open {url} in your browser.", flush=True)
                except Exception:
                    print(f"Open {url} in your browser.", flush=True)
                return

    # Bind before opening the database; never attach to an unrelated server.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind(("127.0.0.1", cfg.port))
        except OSError as exc:
            print(f"Cannot bind {url}: {exc}. No existing process will be stopped.", flush=True)
            return 1
        listener.listen()
        print(f"CyberLife: {url}  (Ctrl+C to stop)", flush=True)
        if args.open_browser:
            threading.Thread(target=open_when_ready, daemon=True).start()
        try:
            server.run(sockets=[listener])
            return 0 if server.started else 1
        finally:
            finished.set()


if __name__ == "__main__":
    raise SystemExit(main())
