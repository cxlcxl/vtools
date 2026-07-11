from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .config import MAX_URL_LENGTH, TASKS_DIR, VENV_BIN_DIR
from .store import TaskStore, utc_now


ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def validate_url(value: Any) -> tuple[str | None, str | None]:
    if not isinstance(value, str):
        return None, "链接必须是文本"
    url = value.strip()
    if not url:
        return None, "链接不能为空"
    if len(url) > MAX_URL_LENGTH:
        return None, "链接过长"
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return None, "链接格式不正确"
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or port is None and not parsed.netloc:
        return None, "请输入以 http:// 或 https:// 开头的有效链接"
    if parsed.username or parsed.password:
        return None, "链接不能包含用户名或密码"
    return url, None


class DownloadManager:
    def __init__(
        self,
        store: TaskStore,
        *,
        project_root: Path,
        output_dir: Path,
        runtime_home: Path,
        max_workers: int = 2,
        task_timeout_seconds: int = 60 * 60,
    ):
        self.store = store
        self.project_root = Path(project_root).resolve()
        self.output_dir = Path(output_dir).resolve()
        self.runtime_home = Path(runtime_home).resolve()
        self.max_workers = max(1, min(max_workers, 4))
        self.task_timeout_seconds = max(60, task_timeout_seconds)
        self.executor = ThreadPoolExecutor(
            max_workers=self.max_workers, thread_name_prefix="videodl"
        )
        self._lock = threading.RLock()
        self._processes: dict[str, subprocess.Popen[bytes]] = {}
        self._futures: dict[str, Future[None]] = {}
        self._closing = False

    def start(self) -> None:
        for task_id in self.store.recover_interrupted():
            self.enqueue(task_id)

    def create(self, values: list[Any]) -> dict[str, list[Any]]:
        response: dict[str, list[Any]] = {
            "created": [],
            "duplicates": [],
            "errors": [],
        }
        seen: set[str] = set()
        for index, value in enumerate(values):
            url, error = validate_url(value)
            if error:
                response["errors"].append(
                    {"index": index, "value": str(value)[:200], "message": error}
                )
                continue
            assert url is not None
            if url in seen:
                response["errors"].append(
                    {"index": index, "value": url, "message": "本次提交中链接重复"}
                )
                continue
            seen.add(url)
            task, was_created = self.store.create_task(url)
            key = "created" if was_created else "duplicates"
            response[key].append(task)
            if was_created:
                self.enqueue(task["id"])
        return response

    def enqueue(self, task_id: str) -> None:
        with self._lock:
            if self._closing:
                return
            existing = self._futures.get(task_id)
            if existing and not existing.done():
                return
            future = self.executor.submit(self._run_task, task_id)
            self._futures[task_id] = future
            future.add_done_callback(
                lambda completed: self._forget_future(task_id, completed)
            )

    def retry(self, task_id: str) -> dict[str, Any] | None:
        if not self.store.reset_for_retry(task_id):
            return None
        self.enqueue(task_id)
        return self.store.get_task(task_id)

    def cancel(self, task_id: str) -> bool:
        if not self.store.mark_cancelled(task_id):
            return False
        with self._lock:
            process = self._processes.get(task_id)
        if process and process.poll() is None:
            self._terminate_process(process)
        return True

    def shutdown(self) -> None:
        with self._lock:
            self._closing = True
            processes = list(self._processes.values())
        for process in processes:
            if process.poll() is None:
                self._terminate_process(process)
        self.executor.shutdown(wait=True, cancel_futures=True)

    def _forget_future(self, task_id: str, future: Future[None]) -> None:
        with self._lock:
            if self._futures.get(task_id) is future:
                self._futures.pop(task_id, None)
        task = self.store.get_task(task_id)
        if task and task["status"] == "queued" and not self._closing:
            self.enqueue(task_id)

    def _run_task(self, task_id: str) -> None:
        task = self.store.get_task(task_id)
        if self._closing or task is None or task["status"] != "queued":
            return
        attempt = int(task["attempt"])
        if not self.store.claim_task(task_id, attempt):
            return

        workspace = TASKS_DIR / task_id / f"attempt-{attempt}"
        task_output = workspace / "downloads"
        phase_file = workspace / "phase.json"
        result_file = workspace / "result.json"
        log_file = workspace / "worker.log"
        process: subprocess.Popen[bytes] | None = None
        last_phase = ""
        published: list[tuple[Path, Path]] = []
        try:
            shutil.rmtree(workspace, ignore_errors=True)
            task_output.mkdir(parents=True, exist_ok=True)
            command = [
                sys.executable,
                "-m",
                "videodl_app.worker",
                "--url",
                task["url"],
                "--output-dir",
                str(task_output),
                "--phase-file",
                str(phase_file),
                "--result-file",
                str(result_file),
            ]
            environment = os.environ.copy()
            environment["HOME"] = str(self.runtime_home)
            environment["XDG_CACHE_HOME"] = str(self.runtime_home / ".cache")
            environment["XDG_CONFIG_HOME"] = str(self.runtime_home / ".config")
            environment["PYTHONUNBUFFERED"] = "1"
            environment["PATH"] = os.pathsep.join(
                (str(VENV_BIN_DIR), environment.get("PATH", ""))
            )
            self.runtime_home.mkdir(parents=True, exist_ok=True)
            with log_file.open("wb") as log_handle:
                with self._lock:
                    if self._closing:
                        self.store.release_claim(task_id, attempt)
                        return
                    process = subprocess.Popen(
                        command,
                        cwd=self.project_root,
                        env=environment,
                        stdout=log_handle,
                        stderr=subprocess.STDOUT,
                        start_new_session=os.name != "nt",
                    )
                    self._processes[task_id] = process
                current = self.store.get_task(task_id)
                if (
                    current is None
                    or current["attempt"] != attempt
                    or current["status"] not in {"parsing", "downloading"}
                ):
                    self._terminate_process(process)
                started_at = time.monotonic()
                while process.poll() is None:
                    if time.monotonic() - started_at > self.task_timeout_seconds:
                        self._terminate_process(process)
                        self.store.fail_task(task_id, "下载超时，请重试", attempt)
                        return
                    last_phase = self._read_phase(
                        task_id, attempt, phase_file, last_phase
                    )
                    time.sleep(0.25)
                last_phase = self._read_phase(
                    task_id, attempt, phase_file, last_phase
                )

            current = self.store.get_task(task_id)
            if self._closing:
                self.store.release_claim(task_id, attempt)
                return
            if (
                current is None
                or current["attempt"] != attempt
                or current["status"] == "cancelled"
            ):
                shutil.rmtree(workspace, ignore_errors=True)
                return
            result = self._load_json(result_file)
            if process.returncode != 0 or result.get("status") != "completed":
                error = self._failure_message(result, log_file)
                self.store.fail_task(task_id, error, attempt)
                return
            finalized_files, published = self._finalize_files(
                task_output, result.get("files", [])
            )
            if not finalized_files:
                self.store.fail_task(
                    task_id, "下载未生成有效文件，请检查源视频后重试", attempt
                )
                return
            title = str(result.get("title") or Path(finalized_files[0]["file_name"]).stem)
            completed = self.store.complete_task(
                task_id,
                title=title[:300],
                source=str(result.get("source") or "VideoDL")[:120],
                cover_url=str(result.get("cover_url") or "")[:2000],
                files=finalized_files,
                expected_attempt=attempt,
            )
            if not completed:
                self._rollback_files(published)
                return
            shutil.rmtree(workspace, ignore_errors=True)
        except Exception as error:
            if published:
                self._rollback_files(published)
            if self._closing:
                self.store.release_claim(task_id, attempt)
            else:
                self.store.fail_task(task_id, self._clean_error(error), attempt)
        finally:
            with self._lock:
                self._processes.pop(task_id, None)

    def _read_phase(
        self, task_id: str, attempt: int, path: Path, previous: str
    ) -> str:
        payload = self._load_json(path)
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        if not payload or encoded == previous:
            return previous
        status = payload.get("status")
        if status not in {"parsing", "downloading"}:
            return encoded
        changes: dict[str, Any] = {"status": status}
        for field, limit in (("title", 300), ("source", 120), ("cover_url", 2000)):
            if payload.get(field):
                changes[field] = str(payload[field])[:limit]
        self.store.update_active_task(
            task_id, expected_attempt=attempt, **changes
        )
        return encoded

    def _finalize_files(
        self, task_output: Path, relative_paths: list[Any]
    ) -> tuple[list[dict[str, Any]], list[tuple[Path, Path]]]:
        finalized: list[dict[str, Any]] = []
        published: list[tuple[Path, Path]] = []
        task_output = task_output.resolve()
        try:
            for value in relative_paths:
                if not isinstance(value, str):
                    continue
                source_path = (task_output / value).resolve()
                if (
                    not source_path.is_relative_to(task_output)
                    or not source_path.is_file()
                    or source_path.stat().st_size <= 0
                ):
                    continue
                relative = Path(value)
                destination = (self.output_dir / relative).resolve()
                if not destination.is_relative_to(self.output_dir):
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination = self._reserve_unique_path(destination)
                try:
                    os.replace(source_path, destination)
                except Exception:
                    destination.unlink(missing_ok=True)
                    raise
                published.append((destination, source_path))
                final_relative = destination.relative_to(self.output_dir).as_posix()
                finalized.append(
                    {
                        "relative_path": final_relative,
                        "file_name": destination.name,
                        "size_bytes": destination.stat().st_size,
                        "media_type": mimetypes.guess_type(destination.name)[0]
                        or "application/octet-stream",
                    }
                )
        except Exception:
            self._rollback_files(published)
            raise
        return finalized, published

    @staticmethod
    def _reserve_unique_path(path: Path) -> Path:
        index = 1
        while True:
            candidate = (
                path
                if index == 1
                else path.with_name(f"{path.stem} ({index}){path.suffix}")
            )
            try:
                descriptor = os.open(
                    candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644
                )
                os.close(descriptor)
                return candidate
            except FileExistsError:
                pass
            index += 1

    @staticmethod
    def _rollback_files(published: list[tuple[Path, Path]]) -> None:
        for destination, source in reversed(published):
            try:
                source.parent.mkdir(parents=True, exist_ok=True)
                os.replace(destination, source)
            except OSError:
                destination.unlink(missing_ok=True)

    @staticmethod
    def _load_json(path: Path) -> dict[str, Any]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _failure_message(self, result: dict[str, Any], log_file: Path) -> str:
        if result.get("error"):
            return self._clean_error(result["error"])
        try:
            log_tail = log_file.read_text(encoding="utf-8", errors="replace")[-1600:]
        except OSError:
            log_tail = ""
        if log_tail.strip():
            return self._clean_error(log_tail)
        return "下载进程异常退出，请重试"

    @staticmethod
    def _clean_error(value: Any) -> str:
        text = ANSI_ESCAPE.sub("", str(value)).strip()
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return (lines[-1] if lines else "下载失败，请重试")[:1000]

    @staticmethod
    def _terminate_process(process: subprocess.Popen[bytes]) -> None:
        try:
            if os.name != "nt":
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.terminate()
            process.wait(timeout=4)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            if process.poll() is None:
                try:
                    if os.name != "nt":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                except ProcessLookupError:
                    pass
