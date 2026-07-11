import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from functools import partial
from pathlib import Path

from videodl_app.config import STATIC_DIR
from videodl_app.server import ReusableThreadingHTTPServer, VideoDLRequestHandler


class FakeStore:
    def __init__(self, file_path):
        self.file_path = file_path

    def list_tasks(self):
        return [{"id": "one", "status": "completed", "files": []}]

    def get_task(self, task_id):
        return {"id": task_id, "status": "queued"}

    def get_file(self, task_id, file_id=None):
        if task_id != "one":
            return None
        return {
            "path": self.file_path,
            "exists": True,
            "media_type": "video/mp4",
            "file_name": self.file_path.name,
        }


class FakeManager:
    def create(self, urls):
        return {"created": [{"id": "new", "url": urls[0]}], "duplicates": [], "errors": []}

    def cancel(self, task_id):
        return True

    def retry(self, task_id):
        return {"id": task_id, "status": "queued"}


class FakeApplication:
    def __init__(self, root):
        self.output_dir = root
        self.static_dir = STATIC_DIR
        self.file_path = root / "sample.mp4"
        self.file_path.write_bytes(b"video")
        self.store = FakeStore(self.file_path)
        self.manager = FakeManager()
        self.can_reveal = False

    def reveal_folder(self):
        raise AssertionError("not expected")

    def reveal_file(self, path):
        raise AssertionError("not expected")


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        application = FakeApplication(Path(self.temporary_directory.name))
        handler = partial(VideoDLRequestHandler, application=application)
        self.server = ReusableThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temporary_directory.cleanup()

    def request(self, path, *, method="GET", payload=None, origin=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, method=method
        )
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if origin:
            request.add_header("Origin", origin)
        return urllib.request.urlopen(request, timeout=3)

    def test_health_and_static_page(self):
        with self.request("/api/health") as response:
            payload = json.load(response)
        self.assertTrue(payload["ok"])
        with self.request("/") as response:
            page = response.read().decode("utf-8")
        self.assertIn("VideoDL", page)

    def test_download_endpoint_serves_recorded_file(self):
        with self.request("/api/downloads/one/file") as response:
            self.assertEqual(response.read(), b"video")
            self.assertIn("attachment", response.headers["Content-Disposition"])

    def test_cross_origin_post_is_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.request(
                "/api/downloads",
                method="POST",
                payload={"urls": ["https://example.com/video"]},
                origin="https://example.com",
            )
        self.assertEqual(raised.exception.code, 403)

    def test_same_origin_post_is_accepted(self):
        with self.request(
            "/api/downloads",
            method="POST",
            payload={"urls": ["https://example.com/video"]},
            origin=f"http://127.0.0.1:{self.port}",
        ) as response:
            payload = json.load(response)
        self.assertEqual(response.status, 202)
        self.assertEqual(payload["created"][0]["id"], "new")


if __name__ == "__main__":
    unittest.main()
