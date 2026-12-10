"""Start the local web UI.

    python -m app.web                 # http://127.0.0.1:8000
    python -m app.web --port 8080 --open

Only this computer can reach it (127.0.0.1). Press Ctrl+C to stop.
"""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser

import uvicorn

from app.web.server import DEFAULT_MAX_UPLOAD_MB, DEFAULT_STORE, create_app

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.web", description="DocMind AI local web UI")
    ap.add_argument("--host", default="127.0.0.1", help="default 127.0.0.1 (this computer only)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--max-upload-mb", type=int, default=DEFAULT_MAX_UPLOAD_MB)
    ap.add_argument("--open", action="store_true", help="open the UI in the default browser")
    args = ap.parse_args(argv)

    if args.host not in LOOPBACK:
        print(f"WARNING: --host {args.host} lets OTHER computers on the network open this UI "
              f"and see uploaded documents.", file=sys.stderr)

    url = f"http://{'127.0.0.1' if args.host in LOOPBACK else args.host}:{args.port}"
    print(f"DocMind AI UI: {url}   (files are kept in {DEFAULT_STORE})")
    if args.open:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run(create_app(max_upload_mb=args.max_upload_mb), host=args.host, port=args.port,
                log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
