import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from videodl_app.manager import DownloadManager
from videodl_app.store import TaskStore


class DownloadManagerTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.output_dir = root / "outputs"
        self.output_dir.mkdir()
        self.store = TaskStore(root / "tasks.sqlite3", self.output_dir)
        self.manager = DownloadManager(
            self.store,
            project_root=root,
            output_dir=self.output_dir,
            runtime_home=root / "home",
            max_workers=1,
        )

    def tearDown(self):
        self.manager.shutdown()
        self.temporary_directory.cleanup()

    def test_concurrent_same_name_files_do_not_overwrite(self):
        root = Path(self.temporary_directory.name)
        first_output = root / "first"
        second_output = root / "second"
        for output, content in ((first_output, b"first"), (second_output, b"second")):
            source = output / "Source"
            source.mkdir(parents=True)
            (source / "video.mp4").write_bytes(content)

        def finalize(output):
            return self.manager._finalize_files(output, ["Source/video.mp4"])

        with ThreadPoolExecutor(max_workers=2) as executor:
            first_future = executor.submit(finalize, first_output)
            second_future = executor.submit(finalize, second_output)
            first_records, _ = first_future.result()
            second_records, _ = second_future.result()

        relative_paths = {
            first_records[0]["relative_path"],
            second_records[0]["relative_path"],
        }
        self.assertEqual(len(relative_paths), 2)
        contents = {
            (self.output_dir / relative_path).read_bytes()
            for relative_path in relative_paths
        }
        self.assertEqual(contents, {b"first", b"second"})


if __name__ == "__main__":
    unittest.main()
