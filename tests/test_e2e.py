import functools
import http.server
import tempfile
import threading
import time
import unittest
from pathlib import Path

import videodl_app.manager as manager_module
from videodl_app.config import PROJECT_ROOT
from videodl_app.manager import DownloadManager
from videodl_app.store import TaskStore


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, _format, *_args):
        return


class LocalDownloadIntegrationTests(unittest.TestCase):
    def test_direct_media_download_runs_through_real_worker(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            media_dir = root / "media"
            media_dir.mkdir()
            fixture = media_dir / "fixture.mp4"
            fixture.write_bytes(
                b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
                + b"local-video-fixture" * 32
            )

            handler = functools.partial(QuietHandler, directory=str(media_dir))
            media_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            media_thread = threading.Thread(
                target=media_server.serve_forever, daemon=True
            )
            media_thread.start()

            output_dir = root / "outputs"
            output_dir.mkdir()
            store = TaskStore(root / "tasks.sqlite3", output_dir)
            original_tasks_dir = manager_module.TASKS_DIR
            manager_module.TASKS_DIR = root / "task-workspaces"
            manager = DownloadManager(
                store,
                project_root=PROJECT_ROOT,
                output_dir=output_dir,
                runtime_home=root / "home",
                max_workers=1,
                task_timeout_seconds=120,
            )
            try:
                url = f"http://127.0.0.1:{media_server.server_address[1]}/fixture.mp4"
                response = manager.create([url])
                task_id = response["created"][0]["id"]
                deadline = time.monotonic() + 90
                task = store.get_task(task_id)
                while task["status"] in {"queued", "parsing", "downloading"}:
                    if time.monotonic() >= deadline:
                        self.fail("download task did not finish before timeout")
                    time.sleep(0.25)
                    task = store.get_task(task_id)

                self.assertEqual(task["status"], "completed", task.get("error"))
                self.assertEqual(len(task["files"]), 1)
                downloaded = output_dir / task["files"][0]["relative_path"]
                self.assertEqual(downloaded.read_bytes(), fixture.read_bytes())
            finally:
                manager.shutdown()
                manager_module.TASKS_DIR = original_tasks_dir
                media_server.shutdown()
                media_server.server_close()
                media_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
