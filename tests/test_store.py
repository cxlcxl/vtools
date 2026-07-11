import tempfile
import unittest
from pathlib import Path

from videodl_app.manager import validate_url
from videodl_app.store import TaskStore


class TaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.output_dir = root / "outputs"
        self.output_dir.mkdir()
        self.store = TaskStore(root / "tasks.sqlite3", self.output_dir)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_validate_url(self):
        self.assertEqual(validate_url("https://example.com/video")[0], "https://example.com/video")
        self.assertIsNotNone(validate_url("ftp://example.com/video")[1])
        self.assertIsNotNone(validate_url("https://user:pass@example.com/video")[1])
        self.assertIsNotNone(validate_url("not-a-url")[1])

    def test_active_duplicate_is_reused(self):
        first, created = self.store.create_task("https://example.com/a")
        duplicate, duplicate_created = self.store.create_task("https://example.com/a")
        self.assertTrue(created)
        self.assertFalse(duplicate_created)
        self.assertEqual(first["id"], duplicate["id"])

    def test_old_attempt_cannot_overwrite_retry(self):
        task, _ = self.store.create_task("https://example.com/a")
        self.assertTrue(self.store.claim_task(task["id"], 1))
        self.assertTrue(self.store.mark_cancelled(task["id"]))
        self.assertTrue(self.store.reset_for_retry(task["id"]))
        self.assertFalse(self.store.fail_task(task["id"], "old worker", 1))
        current = self.store.get_task(task["id"])
        self.assertEqual(current["status"], "queued")
        self.assertEqual(current["attempt"], 2)

    def test_cancel_wins_before_complete_transaction(self):
        task, _ = self.store.create_task("https://example.com/a")
        self.assertTrue(self.store.claim_task(task["id"], 1))
        self.assertTrue(self.store.mark_cancelled(task["id"]))
        completed = self.store.complete_task(
            task["id"],
            title="video",
            source="test",
            cover_url="",
            files=[
                {
                    "relative_path": "test/video.mp4",
                    "file_name": "video.mp4",
                    "size_bytes": 4,
                    "media_type": "video/mp4",
                }
            ],
            expected_attempt=1,
        )
        self.assertFalse(completed)
        self.assertEqual(self.store.get_task(task["id"])["status"], "cancelled")

    def test_history_files_are_imported_once(self):
        media_dir = self.output_dir / "ExampleVideoClient"
        media_dir.mkdir()
        (media_dir / "sample.mp4").write_bytes(b"video")
        self.assertEqual(self.store.sync_history(), 1)
        self.assertEqual(self.store.sync_history(), 0)
        tasks = self.store.list_tasks()
        self.assertEqual(len(tasks), 1)
        self.assertTrue(tasks[0]["is_history"])
        self.assertTrue(tasks[0]["files"][0]["exists"])

    def test_file_resolution_stays_inside_output_root(self):
        self.assertIsNone(self.store.resolve_file("../../outside.mp4"))


if __name__ == "__main__":
    unittest.main()
