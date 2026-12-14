"""Loopback-only preview with the same path prefix and MIME types as GitHub Pages."""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

SITE = Path(__file__).resolve().parents[1] / "site"
PREFIX = "/shixu-dispatch/"
PORT = 39563


class Preview(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".mjs": "application/javascript",
        ".js": "application/javascript",
        ".wasm": "application/wasm",
    }

    def translate_path(self, path):
        p = urlsplit(path).path
        if not p.startswith(PREFIX):
            return str(SITE / "not-found")
        return super().translate_path("/" + p[len(PREFIX) :])

    def log_message(self, *_args):
        pass


if __name__ == "__main__":
    if not (SITE / "index.html").exists():
        raise SystemExit("Run python browser/build.py first.")
    with ThreadingHTTPServer(("127.0.0.1", PORT), partial(Preview, directory=str(SITE))) as server:
        print(f"http://127.0.0.1:{PORT}{PREFIX}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
