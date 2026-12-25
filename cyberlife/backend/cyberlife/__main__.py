import argparse
import sys
from pathlib import Path
import socket
import threading
import webbrowser
import uvicorn
from .config import Settings
from .main import create_app
from .lifecycle import identify, stop, request
from . import __version__

def main():
    parser = argparse.ArgumentParser(description="CyberLife local Mock service")
    parser.add_argument("--ui", action="store_true", help="Serve the built frontend on the API origin")
    parser.add_argument("--open-browser", action="store_true", help="Open the browser after successful startup")
    parser.add_argument("--stop", action="store_true", help="Stop a verified managed instance")
    parser.add_argument("--backup-db", action="store_true", help="Backup stopped local database")
    parser.add_argument("--restore-db", help="Restore a same-schema SQLite or file asset ZIP backup while stopped")
    parser.add_argument("--confirm-restore", action="store_true", help="Confirm replacement with pre-restore backup and authorization reset")
    parser.add_argument("--verify-release", action="store_true", help="Verify portable release manifest")
    parser.add_argument("--desktop-state", action="store_true", help="Report verified local desktop service state")
    windows=parser.add_mutually_exclusive_group()
    windows.add_argument("--desktop-open", action="store_true", help="Open verified local service in Edge app window")
    windows.add_argument("--desktop-browser", dest="desktop_open", action="store_const", const="browser", help="Open verified local service in regular Edge")
    parser.add_argument("--desktop-update",action="store_true",help="Safely retire an older idle managed UI")
    args = parser.parse_args()
    if args.verify_release:
        from .release import verify_release
        try:
            count=verify_release(Path(__file__).resolve().parents[2])
            print(f"Release verified: {count} files.")
            return 0
        except (OSError,ValueError,KeyError,RuntimeError) as exc:
            print("Release verification failed:",exc)
            return 1
    if args.open_browser and not args.ui:
        parser.error("--open-browser requires --ui")
    cfg = Settings.load()
    if args.desktop_update and len(sys.argv)!=2:
        parser.error("Use --desktop-update separately")
    if args.desktop_update or (args.ui and args.open_browser and not any((args.stop,args.desktop_state,args.desktop_open,args.restore_db,args.backup_db))):
        from .desktop import upgrade_idle
        rc=upgrade_idle(cfg)
        if rc:
            print({1:"Safe shutdown not confirmed. Check the original controller.",
                   2:"Unknown, unavailable or newer service. Nothing was stopped.",
                   3:"CyberLife is busy. Wait for tasks to finish and launch again."}[rc],flush=True)
        if args.desktop_update or rc:
            return rc
    if args.desktop_state or args.desktop_open:
        if args.ui or args.stop or args.backup_db or args.restore_db or (args.desktop_state and args.desktop_open):
            parser.error("Choose only one desktop operation")
        from .desktop import state,open_window
        if args.desktop_state:
            import json
            print(json.dumps(state(cfg)),flush=True)
            return 0
        return open_window(cfg,browser=args.desktop_open=="browser")
    if args.backup_db or args.restore_db:
        if args.stop or args.ui or (args.backup_db and args.restore_db):
            parser.error("Choose only one maintenance operation")
        from .maintenance import maintenance
        return maintenance(cfg,args.backup_db,args.restore_db,args.confirm_restore)
    if args.stop:
        return stop(cfg)
    ui = Path(__file__).resolve().parents[2] / "frontend" / "dist-v46-v100-rc1" if args.ui else None
    app = create_app(cfg, ui_dir=ui, stop_callback=lambda: setattr(server,"should_exit",True))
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
            existing=identify(cfg)
            if args.open_browser and existing and existing.get("ui"):
                health=request(cfg.port,"/health")
                if not health or health.get("version")!=__version__:
                    running=health.get("version","unknown") if health else "unknown"
                    print(f"CyberLife version mismatch: running {running}, installed {__version__}. Run Restart-CyberLife.bat to update. No existing process stopped.",flush=True)
                    return 1
                print("CyberLife already running. Opening existing instance.",flush=True)
                webbrowser.open(url+"?mode=local")
                return 0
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
