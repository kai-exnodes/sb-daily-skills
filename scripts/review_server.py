from __future__ import annotations

# Local review server for one run folder. Binds to 127.0.0.1 only. Serves review.html,
# proposals.json and files directly inside <run>/ui/ and <run>/assets/.
# POST /decisions validates the body and writes decisions.json atomically.

import argparse
import json
import os
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ds_common import now_iso, read_json, write_json_atomic

LOOPBACK_HOSTS = ("127.0.0.1",)
STATIC_DIRS = ("ui", "assets")
MAX_BODY = 5 * 1024 * 1024
DECISION_STATUSES = ("approved", "edited", "rejected")
CONTENT_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".json": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8", ".txt": "text/plain; charset=utf-8",
}


def resolve_static(run_dir: Path, url_path: str) -> Path | None:
    """File for /ui/<name> or /assets/<name>, or None.

    Exactly one file name after the folder; no "." or ".." segments; the resolved path
    (symlinks followed) must stay inside run_dir and be a regular file."""
    parts = unquote(url_path).split("/")
    if len(parts) != 3 or parts[0] != "" or parts[1] not in STATIC_DIRS:
        return None
    name = parts[2]
    if name in ("", ".", "..") or "\\" in name or "\x00" in name:
        return None
    root = run_dir.resolve()
    candidate = (root / parts[1] / name).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate


def validate_decisions(body, proposals: dict) -> str | None:
    """Error message, or None when the body can be saved."""
    if not isinstance(body, dict):
        return "body must be a JSON object"
    if body.get("runId") != proposals.get("runId"):
        return "runId does not match this review page"
    decisions = body.get("decisions")
    if not isinstance(decisions, dict):
        return "decisions must be an object"
    known = {item.get("id") for item in proposals.get("items") or []}
    for item_id, decision in decisions.items():
        if item_id not in known:
            return f"unknown item id: {item_id}"
        if not isinstance(decision, dict):
            return f"decision for {item_id} must be an object"
        if decision.get("status") not in DECISION_STATUSES:
            return f"decision for {item_id} has an invalid status"
        if not isinstance(decision.get("edits", {}), dict):
            return f"edits for {item_id} must be an object"
    return None


def make_server(run_dir, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    if host not in LOOPBACK_HOSTS:
        raise ValueError(f"review server binds to 127.0.0.1 only, not {host}")
    root = Path(run_dir).resolve()

    class Handler(BaseHTTPRequestHandler):
        server_version = "ds-review/0.1"

        def log_message(self, fmt, *args):
            return

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data: dict) -> None:
            self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _not_found(self) -> None:
            self._json(404, {"ok": False, "error": "not found"})

        def _file(self, path: Path) -> None:
            if not path.is_file():
                self._not_found()
                return
            content_type = CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")
            self._send(200, path.read_bytes(), content_type)

        def _host_ok(self) -> bool:
            # DNS-rebinding protection: only our own loopback names and port are served.
            port = self.server.server_address[1]
            if self.headers.get("Host") in ("127.0.0.1:%d" % port, "localhost:%d" % port):
                return True
            self._json(403, {"ok": False, "error": "host not allowed"})
            return False

        def do_GET(self):
            if not self._host_ok():
                return
            path = urlsplit(self.path).path
            if path in ("/", "/index.html", "/review.html"):
                self._file(root / "review.html")
            elif path == "/proposals.json":
                self._file(root / "proposals.json")
            else:
                target = resolve_static(root, path)
                if target is None:
                    self._not_found()
                else:
                    self._file(target)

        def do_POST(self):
            if not self._host_ok():
                return
            if urlsplit(self.path).path != "/decisions":
                self._not_found()
                return
            # Block cross-site posts: a browser only sends application/json cross-origin
            # after a CORS preflight, which this server never approves; and a page from
            # another origin always sends an Origin header that differs from ours.
            content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if content_type != "application/json":
                self._json(400, {"ok": False, "error": "Content-Type must be application/json"})
                return
            origin = self.headers.get("Origin")
            port = self.server.server_address[1]
            if origin and origin not in ("http://127.0.0.1:%d" % port, "http://localhost:%d" % port):
                self._json(403, {"ok": False, "error": "cross-origin request refused"})
                return
            if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Length") is None:
                self._json(411, {"ok": False, "error": "Content-Length required"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_BODY:
                self._json(400, {"ok": False, "error": "missing or too large body"})
                return
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                self._json(400, {"ok": False, "error": "invalid JSON"})
                return
            try:
                proposals = read_json(root / "proposals.json")
            except (OSError, ValueError):
                self._json(500, {"ok": False, "error": "proposals.json missing or unreadable"})
                return
            error = validate_decisions(body, proposals)
            if error:
                self._json(400, {"ok": False, "error": error})
                return
            decisions = body["decisions"]
            write_json_atomic(root / "decisions.json", {
                "runId": body["runId"],
                "submittedAt": body.get("submittedAt") or now_iso(),
                "receivedAt": now_iso(),
                "decisions": decisions,
            })
            self._json(200, {"ok": True, "count": len(decisions)})

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def _raise_interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None, ready=None) -> int:
    """Serve until interrupted. ready(server), if given, is called just before serving starts
    (tests use it to get the server and call server.shutdown() from another thread)."""
    parser = argparse.ArgumentParser(description="Serve a ds review page on 127.0.0.1.")
    parser.add_argument("--run", required=True, help="run folder holding review.html")
    parser.add_argument("--port", type=int, default=0, help="0 picks a free port")
    args = parser.parse_args(argv)
    run_dir = Path(args.run).resolve()
    if not (run_dir / "review.html").is_file():
        print(f"review.html not found in {run_dir}", file=sys.stderr)
        return 1
    try:
        server = make_server(run_dir, port=args.port)
    except OSError as exc:
        print(f"could not start the review server on port {args.port}: {exc.strerror or exc}",
              file=sys.stderr)
        return 1
    port = server.server_address[1]
    stopped = run_dir / "server.stopped"
    if stopped.exists():
        stopped.unlink()
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _raise_interrupt)
    print(f"DS_REVIEW_URL=http://127.0.0.1:{port}/", flush=True)
    try:
        (run_dir / "server.pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
        if ready is not None:
            ready(server)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        stopped.write_text(now_iso() + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
