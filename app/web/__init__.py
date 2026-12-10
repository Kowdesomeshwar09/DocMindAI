"""Local web UI for Layers 1 + 2.  Start it with:  python -m app.web"""

from app.web.server import create_app

__all__ = ["create_app"]
