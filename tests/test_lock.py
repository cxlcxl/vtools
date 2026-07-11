import tempfile
import unittest
from pathlib import Path

from videodl_app.lock import ApplicationLock


class ApplicationLockTests(unittest.TestCase):
    def test_second_instance_is_rejected_until_release(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            lock_path = Path(temporary_directory) / "app.lock"
            first = ApplicationLock(lock_path)
            second = ApplicationLock(lock_path)
            first.acquire()
            try:
                with self.assertRaises(RuntimeError):
                    second.acquire()
            finally:
                first.release()
            second.acquire()
            second.release()


if __name__ == "__main__":
    unittest.main()
