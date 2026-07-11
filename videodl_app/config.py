from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_DATA_DIR = PROJECT_ROOT / ".videodl"
DATABASE_PATH = APP_DATA_DIR / "downloads.sqlite3"
LOCK_PATH = APP_DATA_DIR / "app.lock"
TASKS_DIR = APP_DATA_DIR / "tasks"
RUNTIME_HOME = APP_DATA_DIR / "home"
OUTPUT_DIR = PROJECT_ROOT / "videodl_outputs"
STATIC_DIR = PROJECT_ROOT / "static"
VENV_BIN_DIR = PROJECT_ROOT / ".venv" / "bin"

MAX_URLS_PER_REQUEST = 20
MAX_URL_LENGTH = 4096
ACTIVE_STATUSES = ("queued", "parsing", "downloading")
TERMINAL_STATUSES = ("completed", "failed", "cancelled")

MEDIA_EXTENSIONS = {
    ".3gp",
    ".aac",
    ".avi",
    ".flac",
    ".flv",
    ".m4a",
    ".m4v",
    ".mkv",
    ".mov",
    ".mp3",
    ".mp4",
    ".mpeg",
    ".mpg",
    ".ogg",
    ".opus",
    ".ts",
    ".wav",
    ".webm",
}


def ensure_directories() -> None:
    for directory in (APP_DATA_DIR, TASKS_DIR, RUNTIME_HOME, OUTPUT_DIR):
        directory.mkdir(parents=True, exist_ok=True)
