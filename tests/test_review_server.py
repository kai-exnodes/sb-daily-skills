from __future__ import annotations

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import contextlib
import http.client
import io
import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

import review_server
from review_server import make_server, resolve_static

RUN_ID = "2026-12-16-1430"
PNG = b"\x89PNG\r\n\x1a\nfake"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def make_run(tmp):
    run_dir = Path(tmp) / "runs" / RUN_ID
    (run_dir / "ui").mkdir(parents=True)
    (run_dir / "assets").mkdir()
    (run_dir / "review.html").write_text("<!DOCTYPE html><title>ds review</title>", encoding="utf-8")
    proposals = {"runId": RUN_ID, "mode": "status", "items": [
        {"id": "tasks-512-comment", "tab": "tasks", "action": {"type": "trello_comment"}},
        {"id": "bugs-545-ask", "tab": "bugs", "action": {"type": "ask_more_info"}},
    ]}
    (run_dir / "proposals.json").write_text(json.dumps(proposals), encoding="utf-8")
    (run_dir / "state.json").write_text(json.dumps({"runId": RUN_ID, "stage": "review"}), encoding="utf-8")
    (run_dir / "ui" / "x.png").write_bytes(PNG)
    (run_dir / "assets" / "512-1.png").write_bytes(PNG)
    (Path(tmp) / "outside.txt").write_text("secret", encoding="utf-8")
    return run_dir


def request(url, data=None, method=None):
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with OPENER.open(req, timeout=5) as resp:
            return resp.status, resp.read(), resp.headers.get("Content-Type")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type")


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = make_run(self.tmp.name)
        self.server = make_server(self.run_dir, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
        self.tmp.cleanup()

    def post_json(self, data):
        return request(self.base + "/decisions", json.dumps(data).encode("utf-8"), "POST")

    def raw(self, method, path, headers, body=None, encode_chunked=False):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for key, value in headers.items():
                conn.putheader(key, value)
            conn.endheaders(body, encode_chunked=encode_chunked)
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()

    def test_foreign_host_header_is_refused(self):
        port = self.server.server_address[1]
        for host in ("evil.example", "evil.example:%d" % port, "127.0.0.1:1", "127.0.0.1", "localhost:1"):
            status, body = self.raw("GET", "/proposals.json", {"Host": host})
            self.assertEqual(status, 403, host)
            self.assertNotIn(RUN_ID.encode(), body)
        status, _ = self.raw("GET", "/proposals.json", {})
        self.assertEqual(status, 403)
        data = json.dumps({"runId": RUN_ID, "decisions": {}}).encode("utf-8")
        status, _ = self.raw("POST", "/decisions", {"Host": "evil.example:%d" % port,
                                                    "Content-Type": "application/json",
                                                    "Content-Length": str(len(data))}, data)
        self.assertEqual(status, 403)
        self.assertFalse((self.run_dir / "decisions.json").exists())

    def test_loopback_host_headers_are_accepted(self):
        port = self.server.server_address[1]
        for host in ("127.0.0.1:%d" % port, "localhost:%d" % port):
            self.assertEqual(self.raw("GET", "/proposals.json", {"Host": host})[0], 200, host)

    def test_chunked_post_without_content_length_is_411(self):
        port = self.server.server_address[1]
        data = json.dumps({"runId": RUN_ID, "decisions": {}}).encode("utf-8")
        status, _ = self.raw("POST", "/decisions", {"Host": "127.0.0.1:%d" % port,
                                                    "Content-Type": "application/json",
                                                    "Transfer-Encoding": "chunked"},
                             iter([data]), encode_chunked=True)
        self.assertEqual(status, 411)
        self.assertFalse((self.run_dir / "decisions.json").exists())

    def test_post_needs_json_content_type(self):
        body = json.dumps({"runId": RUN_ID, "decisions": {}}).encode("utf-8")
        req = urllib.request.Request(self.base + "/decisions", data=body, method="POST")
        req.add_header("Content-Type", "text/plain")
        try:
            with OPENER.open(req, timeout=5) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        self.assertEqual(status, 400)
        self.assertFalse((self.run_dir / "decisions.json").exists())

    def test_post_from_another_origin_is_refused(self):
        body = json.dumps({"runId": RUN_ID, "decisions": {}}).encode("utf-8")
        req = urllib.request.Request(self.base + "/decisions", data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Origin", "https://evil.example")
        try:
            with OPENER.open(req, timeout=5) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        self.assertEqual(status, 403)
        self.assertFalse((self.run_dir / "decisions.json").exists())

    def test_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        with self.assertRaises(ValueError):
            make_server(self.run_dir, host="0.0.0.0", port=0)

    def test_get_root_serves_review_html(self):
        status, body, ctype = request(self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn(b"ds review", body)
        self.assertTrue(ctype.startswith("text/html"))

    def test_get_proposals(self):
        status, body, ctype = request(self.base + "/proposals.json")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["runId"], RUN_ID)
        self.assertTrue(ctype.startswith("application/json"))

    def test_get_ui_and_assets_files(self):
        status, body, ctype = request(self.base + "/ui/x.png")
        self.assertEqual((status, body, ctype), (200, PNG, "image/png"))
        status, body, _ = request(self.base + "/assets/512-1.png?v=2")
        self.assertEqual((status, body), (200, PNG))

    def test_path_traversal_is_404(self):
        for path in ("/assets/../state.json", "/ui/%2e%2e/state.json", "/ui/..%2fstate.json",
                     "/ui/%2e%2e%2f%2e%2e%2foutside.txt", "/assets/..", "/ui/", "/ui/sub/x.png",
                     "/state.json", "/decisions.json", "/../outside.txt"):
            status, body, _ = request(self.base + path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"secret", body)
            self.assertNotIn(b'"stage"', body)

    def test_symlink_out_of_run_dir_is_404(self):
        os.symlink(str(Path(self.tmp.name) / "outside.txt"), str(self.run_dir / "ui" / "link.png"))
        status, body, _ = request(self.base + "/ui/link.png")
        self.assertEqual(status, 404)

    def test_unknown_path_is_404(self):
        self.assertEqual(request(self.base + "/nope")[0], 404)
        self.assertEqual(request(self.base + "/ui/missing.png")[0], 404)
        self.assertEqual(request(self.base + "/other", b"{}", "POST")[0], 404)

    def test_post_valid_decisions(self):
        data = {"runId": RUN_ID, "submittedAt": "2026-12-16T15:00:00Z", "decisions": {
            "tasks-512-comment": {"status": "edited", "edits": {"text": "🤖 ds: new"}, "note": "ok"},
            "bugs-545-ask": {"status": "rejected", "edits": {}, "note": ""}}}
        status, body, _ = self.post_json(data)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True, "count": 2})
        saved = json.loads((self.run_dir / "decisions.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["runId"], RUN_ID)
        self.assertEqual(saved["submittedAt"], "2026-12-16T15:00:00Z")
        self.assertRegex(saved["receivedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(saved["decisions"], data["decisions"])
        self.assertEqual(sorted(p.name for p in self.run_dir.iterdir()),
                         ["assets", "decisions.json", "proposals.json", "review.html", "state.json", "ui"])

    def test_post_empty_decisions_is_ok(self):
        status, body, _ = self.post_json({"runId": RUN_ID, "submittedAt": "t", "decisions": {}})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["count"], 0)

    def assert_rejected(self, status, body):
        self.assertEqual(status, 400)
        reply = json.loads(body)
        self.assertFalse(reply["ok"])
        self.assertTrue(reply["error"])
        self.assertFalse((self.run_dir / "decisions.json").exists())

    def test_wrong_run_id(self):
        self.assert_rejected(*self.post_json({"runId": "other", "decisions": {}})[:2])

    def test_non_dict_decisions(self):
        self.assert_rejected(*self.post_json({"runId": RUN_ID, "decisions": ["tasks-512-comment"]})[:2])

    def test_invalid_json(self):
        self.assert_rejected(*request(self.base + "/decisions", b"{not json", "POST")[:2])

    def test_body_not_object(self):
        self.assert_rejected(*self.post_json([1, 2])[:2])

    def test_unknown_item_id(self):
        self.assert_rejected(*self.post_json({"runId": RUN_ID, "decisions": {
            "tasks-999-comment": {"status": "approved", "edits": {}, "note": ""}}})[:2])

    def test_bad_status(self):
        self.assert_rejected(*self.post_json({"runId": RUN_ID, "decisions": {
            "tasks-512-comment": {"status": "pending", "edits": {}, "note": ""}}})[:2])

    def test_resolve_static_helper(self):
        root = self.run_dir
        self.assertEqual(resolve_static(root, "/ui/x.png"), (root / "ui" / "x.png").resolve())
        self.assertIsNone(resolve_static(root, "/ui/../state.json"))
        self.assertIsNone(resolve_static(root, "/other/x.png"))


class MainTest(unittest.TestCase):
    def test_main_writes_pid_url_and_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = make_run(tmp)
            (run_dir / "server.stopped").write_text("old", encoding="utf-8")
            started = threading.Event()
            holder = {}

            def ready(server):
                holder["server"] = server
                holder["stopped_at_start"] = (run_dir / "server.stopped").exists()
                started.set()

            def run():
                holder["code"] = review_server.main(["--run", str(run_dir), "--port", "0"], ready=ready)

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                thread = threading.Thread(target=run, daemon=True)
                thread.start()
                self.assertTrue(started.wait(5))
                port = holder["server"].server_address[1]
                status, body, _ = request("http://127.0.0.1:%d/" % port)
                holder["server"].shutdown()
                thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(status, 200)
            self.assertEqual(holder["code"], 0)
            self.assertFalse(holder["stopped_at_start"])
            self.assertIn("DS_REVIEW_URL=http://127.0.0.1:%d/" % port, out.getvalue())
            self.assertEqual((run_dir / "server.pid").read_text(encoding="utf-8").strip(), str(os.getpid()))
            self.assertRegex((run_dir / "server.stopped").read_text(encoding="utf-8").strip(),
                             r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_main_without_review_html_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "empty"
            run_dir.mkdir()
            with contextlib.redirect_stderr(io.StringIO()) as err:
                code = review_server.main(["--run", str(run_dir)])
            self.assertEqual(code, 1)
            self.assertIn("review.html", err.getvalue())
            self.assertFalse((run_dir / "server.pid").exists())

    def test_main_port_in_use_exits_1_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = make_run(tmp)
            blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            blocker.bind(("127.0.0.1", 0))
            blocker.listen(1)
            try:
                port = blocker.getsockname()[1]
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    code = review_server.main(["--run", str(run_dir), "--port", str(port)])
            finally:
                blocker.close()
            self.assertEqual(code, 1)
            self.assertIn("port", err.getvalue().lower())
            self.assertNotIn("Traceback", err.getvalue())
            self.assertFalse((run_dir / "server.pid").exists())
            self.assertFalse((run_dir / "server.stopped").exists())
