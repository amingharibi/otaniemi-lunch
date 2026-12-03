"""Local HTTP server for the Otaniemi Lunch Buffet & Student Menu Board."""

from __future__ import annotations

import json
import mimetypes
import os
import sys
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from scrapers import fetch_all_menus

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")


class LunchBoardHandler(BaseHTTPRequestHandler):
    server_version = "OtaniemiLunchBoard/1.0"

    def log_message(self, format: str, *args) -> None:
        # Keep logs concise and clean
        sys.stdout.write(f"[{self.log_date_time_string()}] {format % args}\n")
        sys.stdout.flush()

    def _send_json(self, data: dict, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, rel_path: str) -> None:
        clean_rel = os.path.normpath(rel_path.lstrip("/")).replace("\\", "/")
        if clean_rel in ("", "."):
            clean_rel = "index.html"
        if ".." in clean_rel.split("/"):
            self.send_error(HTTPStatus.FORBIDDEN, "Forbidden")
            return

        full_path = os.path.join(STATIC_DIR, clean_rel)
        if not os.path.isfile(full_path):
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return

        ctype, _ = mimetypes.guess_type(full_path)
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype = f"{ctype}; charset=utf-8"

        with open(full_path, "rb") as f:
            content = f.read()

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/week", "/week/"):
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", "/#week")
            self.end_headers()
            return

        if path == "/api/health":
            self._send_json({"ok": True, "service": "otaniemi-lunch-board"})
            return

        if path == "/api/menus":
            force_refresh = qs.get("refresh", ["0"])[0] in ("1", "true", "yes")
            try:
                payload = fetch_all_menus(force_refresh=force_refresh)
                self._send_json(payload)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        self._send_file(path)


def run_server(host: str = "127.0.0.1", port: int = 8765) -> None:
    # Warm up cache on startup so first browser load is instant
    print(f"Warming up live menus for Otaniemi Lunch Board...")
    try:
        data = fetch_all_menus(force_refresh=False)
        ok_count = sum(1 for r in data.get("restaurants", []) if r.get("status") == "ok")
        print(f"Ready: {ok_count}/{len(data.get('restaurants', []))} restaurants loaded (Week: {data.get('week_label')}).")
    except Exception as exc:
        print(f"Warning during initial warm-up: {exc}")

    httpd = ThreadingHTTPServer((host, port), LunchBoardHandler)
    print(f"Serving Otaniemi Lunch Board at http://{host}:{port}")
    sys.stdout.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8765"))
    default_host = "0.0.0.0" if os.environ.get("PORT") or os.environ.get("RENDER") else "127.0.0.1"
    host = os.environ.get("HOST", default_host)
    run_server(host=host, port=port)
