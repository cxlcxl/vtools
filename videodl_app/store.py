from __future__ import annotations

import hashlib
import mimetypes
import sqlite3
import uuid
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .config import ACTIVE_STATUSES, MEDIA_EXTENSIONS


TASK_FIELDS = {
    "status",
    "title",
    "source",
    "cover_url",
    "error",
    "started_at",
    "completed_at",
    "updated_at",
    "attempt",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TaskStore:
    def __init__(self, database_path: Path, output_dir: Path):
        self.database_path = Path(database_path)
        self.output_dir = Path(output_dir).resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=20)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 20000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS downloads (
                    id TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    status TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    is_history INTEGER NOT NULL DEFAULT 0,
                    attempt INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS files (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES downloads(id) ON DELETE CASCADE,
                    relative_path TEXT NOT NULL UNIQUE,
                    file_name TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    media_type TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS downloads_created_at_idx
                    ON downloads(created_at DESC);
                CREATE UNIQUE INDEX IF NOT EXISTS downloads_active_url_idx
                    ON downloads(url)
                    WHERE url != '' AND status IN ('queued', 'parsing', 'downloading');
                """
            )

    def recover_interrupted(self) -> list[str]:
        now = utc_now()
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE downloads
                SET status = 'queued', error = '', started_at = NULL,
                    completed_at = NULL, updated_at = ?
                WHERE status IN ('parsing', 'downloading')
                """,
                (now,),
            )
            rows = connection.execute(
                "SELECT id FROM downloads WHERE status = 'queued' ORDER BY created_at"
            ).fetchall()
        return [row["id"] for row in rows]

    def create_task(self, url: str) -> tuple[dict[str, Any], bool]:
        task_id = uuid.uuid4().hex
        now = utc_now()
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO downloads (
                        id, url, status, created_at, updated_at
                    ) VALUES (?, ?, 'queued', ?, ?)
                    """,
                    (task_id, url, now, now),
                )
        except sqlite3.IntegrityError:
            with self._connection() as connection:
                row = connection.execute(
                    """
                    SELECT * FROM downloads
                    WHERE url = ? AND status IN ('queued', 'parsing', 'downloading')
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (url,),
                ).fetchone()
            if row is None:
                raise
            return self._serialize_task(row, []), False
        task = self.get_task(task_id)
        if task is None:
            raise RuntimeError("Task could not be created")
        return task, True

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM downloads WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                return None
            files = connection.execute(
                "SELECT * FROM files WHERE task_id = ? ORDER BY created_at, file_name",
                (task_id,),
            ).fetchall()
        return self._serialize_task(row, files)

    def list_tasks(self) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM downloads ORDER BY created_at DESC, id DESC"
            ).fetchall()
            file_rows = connection.execute(
                "SELECT * FROM files ORDER BY created_at, file_name"
            ).fetchall()
        files_by_task: dict[str, list[sqlite3.Row]] = defaultdict(list)
        for file_row in file_rows:
            files_by_task[file_row["task_id"]].append(file_row)
        return [self._serialize_task(row, files_by_task[row["id"]]) for row in rows]

    def update_task(self, task_id: str, **changes: Any) -> bool:
        invalid_fields = set(changes) - TASK_FIELDS
        if invalid_fields:
            raise ValueError(f"Unsupported task fields: {sorted(invalid_fields)}")
        if not changes:
            return False
        changes.setdefault("updated_at", utc_now())
        assignments = ", ".join(f"{field} = ?" for field in changes)
        values = [changes[field] for field in changes]
        with self._connection() as connection:
            cursor = connection.execute(
                f"UPDATE downloads SET {assignments} WHERE id = ?",
                (*values, task_id),
            )
        return cursor.rowcount > 0

    def update_active_task(self, task_id: str, **changes: Any) -> bool:
        expected_attempt = changes.pop("expected_attempt", None)
        invalid_fields = set(changes) - TASK_FIELDS
        if invalid_fields:
            raise ValueError(f"Unsupported task fields: {sorted(invalid_fields)}")
        if not changes:
            return False
        changes.setdefault("updated_at", utc_now())
        assignments = ", ".join(f"{field} = ?" for field in changes)
        values = [changes[field] for field in changes]
        placeholders = ",".join("?" for _ in ACTIVE_STATUSES)
        attempt_clause = " AND attempt = ?" if expected_attempt is not None else ""
        attempt_values: tuple[Any, ...] = (
            (expected_attempt,) if expected_attempt is not None else ()
        )
        with self._connection() as connection:
            cursor = connection.execute(
                f"""
                UPDATE downloads SET {assignments}
                WHERE id = ? AND status IN ({placeholders}){attempt_clause}
                """,
                (*values, task_id, *ACTIVE_STATUSES, *attempt_values),
            )
        return cursor.rowcount > 0

    def claim_task(self, task_id: str, attempt: int) -> bool:
        now = utc_now()
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE downloads
                SET status = 'parsing', error = '', started_at = ?,
                    completed_at = NULL, updated_at = ?
                WHERE id = ? AND status = 'queued' AND attempt = ?
                """,
                (now, now, task_id, attempt),
            )
        return cursor.rowcount > 0

    def release_claim(self, task_id: str, attempt: int) -> bool:
        now = utc_now()
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE downloads
                SET status = 'queued', error = '', started_at = NULL,
                    completed_at = NULL, updated_at = ?
                WHERE id = ? AND status IN ('parsing', 'downloading')
                    AND attempt = ?
                """,
                (now, task_id, attempt),
            )
        return cursor.rowcount > 0

    def mark_cancelled(self, task_id: str) -> bool:
        now = utc_now()
        placeholders = ",".join("?" for _ in ACTIVE_STATUSES)
        with self._connection() as connection:
            cursor = connection.execute(
                f"""
                UPDATE downloads
                SET status = 'cancelled', error = '', completed_at = ?, updated_at = ?
                WHERE id = ? AND status IN ({placeholders})
                """,
                (now, now, task_id, *ACTIVE_STATUSES),
            )
        return cursor.rowcount > 0

    def reset_for_retry(self, task_id: str) -> bool:
        now = utc_now()
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE downloads
                SET status = 'queued', title = '', source = '', cover_url = '',
                    error = '', started_at = NULL, completed_at = NULL,
                    attempt = attempt + 1, updated_at = ?
                WHERE id = ? AND status IN ('failed', 'cancelled') AND is_history = 0
                """,
                (now, task_id),
            )
        return cursor.rowcount > 0

    def complete_task(
        self,
        task_id: str,
        *,
        title: str,
        source: str,
        cover_url: str,
        files: Iterable[dict[str, Any]],
        expected_attempt: int,
    ) -> bool:
        now = utc_now()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status, attempt FROM downloads WHERE id = ?", (task_id,)
            ).fetchone()
            if (
                row is None
                or row["status"] not in ACTIVE_STATUSES
                or row["attempt"] != expected_attempt
            ):
                connection.rollback()
                return False
            for item in files:
                connection.execute(
                    """
                    INSERT INTO files (
                        id, task_id, relative_path, file_name,
                        size_bytes, media_type, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uuid.uuid4().hex,
                        task_id,
                        item["relative_path"],
                        item["file_name"],
                        item["size_bytes"],
                        item["media_type"],
                        now,
                    ),
                )
            cursor = connection.execute(
                """
                UPDATE downloads
                SET status = 'completed', title = ?, source = ?, cover_url = ?,
                    error = '', completed_at = ?, updated_at = ?
                WHERE id = ? AND attempt = ?
                    AND status IN ('queued', 'parsing', 'downloading')
                """,
                (title, source, cover_url, now, now, task_id, expected_attempt),
            )
            if cursor.rowcount != 1:
                connection.rollback()
                return False
            connection.commit()
            return True
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def fail_task(self, task_id: str, error: str, expected_attempt: int) -> bool:
        now = utc_now()
        return self.update_active_task(
            task_id,
            status="failed",
            error=error,
            completed_at=now,
            updated_at=now,
            expected_attempt=expected_attempt,
        )

    def get_file(
        self, task_id: str, file_id: str | None = None
    ) -> dict[str, Any] | None:
        query = "SELECT * FROM files WHERE task_id = ?"
        parameters: tuple[str, ...] = (task_id,)
        if file_id:
            query += " AND id = ?"
            parameters = (task_id, file_id)
        query += " ORDER BY created_at, file_name LIMIT 1"
        with self._connection() as connection:
            row = connection.execute(query, parameters).fetchone()
        if row is None:
            return None
        data = dict(row)
        path = self.resolve_file(data["relative_path"])
        data["path"] = path
        data["exists"] = bool(path and path.is_file())
        return data

    def resolve_file(self, relative_path: str) -> Path | None:
        candidate = (self.output_dir / relative_path).resolve()
        if not candidate.is_relative_to(self.output_dir):
            return None
        return candidate

    def sync_history(self) -> int:
        imported = 0
        if not self.output_dir.exists():
            return imported
        for path in sorted(self.output_dir.rglob("*")):
            if (
                not path.is_file()
                or path.name.startswith(".")
                or path.suffix.lower() not in MEDIA_EXTENSIONS
            ):
                continue
            relative_path = path.relative_to(self.output_dir).as_posix()
            with self._connection() as connection:
                exists = connection.execute(
                    "SELECT 1 FROM files WHERE relative_path = ?", (relative_path,)
                ).fetchone()
                if exists:
                    continue
                digest = hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:20]
                task_id = f"history-{digest}"
                timestamp = datetime.fromtimestamp(
                    path.stat().st_mtime, timezone.utc
                ).isoformat(timespec="seconds")
                source = path.parent.name if path.parent != self.output_dir else "本地文件"
                connection.execute(
                    """
                    INSERT OR IGNORE INTO downloads (
                        id, url, status, title, source, is_history,
                        created_at, updated_at, completed_at
                    ) VALUES (?, '', 'completed', ?, ?, 1, ?, ?, ?)
                    """,
                    (task_id, path.stem, source, timestamp, timestamp, timestamp),
                )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO files (
                        id, task_id, relative_path, file_name,
                        size_bytes, media_type, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uuid.uuid4().hex,
                        task_id,
                        relative_path,
                        path.name,
                        path.stat().st_size,
                        mimetypes.guess_type(path.name)[0]
                        or "application/octet-stream",
                        timestamp,
                    ),
                )
            imported += 1
        return imported

    def _serialize_task(
        self, row: sqlite3.Row, files: Iterable[sqlite3.Row]
    ) -> dict[str, Any]:
        task = dict(row)
        task["is_history"] = bool(task["is_history"])
        serialized_files = []
        for file_row in files:
            item = dict(file_row)
            path = self.resolve_file(item["relative_path"])
            item["exists"] = bool(path and path.is_file())
            item.pop("task_id", None)
            serialized_files.append(item)
        task["files"] = serialized_files
        return task
