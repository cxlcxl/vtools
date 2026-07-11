from __future__ import annotations

import argparse
import json
import os
import re
import traceback
from pathlib import Path
from typing import Any

from .config import MEDIA_EXTENSIONS


ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    temporary_path.replace(path)


def clean_value(value: Any, limit: int = 500) -> str:
    if value is None:
        return ""
    text = ANSI_ESCAPE.sub("", str(value)).strip()
    return text[:limit]


def collect_files(output_dir: Path) -> list[str]:
    files: list[str] = []
    if not output_dir.exists():
        return files
    for source_dir in output_dir.iterdir():
        if not source_dir.is_dir() or source_dir.name.startswith("."):
            continue
        for path in source_dir.iterdir():
            if (
                path.is_file()
                and not path.name.startswith(".")
                and path.suffix.lower() in MEDIA_EXTENSIONS
                and path.stat().st_size > 0
            ):
                files.append(path.relative_to(output_dir).as_posix())
    return sorted(files)


def download_video_infos(client: Any, video_infos: list[Any]) -> list[Any]:
    from videodl.modules import (  # pylint: disable=import-outside-toplevel
        BuildCommonVideoClient,
        BuildVideoClient,
    )

    classified: dict[str, list[Any]] = {}
    downloaded: list[Any] = []
    for video_info in video_infos:
        classified.setdefault(video_info.source, []).append(video_info)
    for source, source_infos in classified.items():
        if source == client.web_media_grabber.source:
            downloaded.extend(
                client.web_media_grabber.download(
                    video_infos=source_infos,
                    num_threadings=client.clients_threadings.get(source, 5),
                    request_overrides=client.requests_overrides.get(source, {}),
                )
            )
            continue
        if source in client.video_clients:
            if isinstance(client.video_clients[source], dict):
                client.video_clients[source] = BuildVideoClient(
                    module_cfg=client.video_clients[source]["cfg"]
                )
            source_client = client.video_clients[source]
        else:
            if isinstance(client.common_video_clients[source], dict):
                client.common_video_clients[source] = BuildCommonVideoClient(
                    module_cfg=client.common_video_clients[source]["cfg"]
                )
            source_client = client.common_video_clients[source]
        downloaded.extend(
            source_client.download(
                video_infos=source_infos,
                num_threadings=client.clients_threadings.get(source, 5),
                request_overrides=client.requests_overrides.get(source, {}),
            )
        )
    return downloaded


def successful_files(output_dir: Path, video_infos: list[Any]) -> list[str]:
    files: set[str] = set()
    output_dir = output_dir.resolve()
    for video_info in video_infos:
        for value in (video_info.save_path, video_info.audio_save_path):
            if not value:
                continue
            path = Path(str(value)).resolve()
            if (
                path.is_relative_to(output_dir)
                and path.is_file()
                and path.stat().st_size > 0
            ):
                files.add(path.relative_to(output_dir).as_posix())
    return sorted(files)


def run(url: str, output_dir: Path, phase_file: Path, result_file: Path) -> int:
    try:
        write_json(phase_file, {"status": "parsing"})

        from videodl.modules import (  # pylint: disable=import-outside-toplevel
            CommonVideoClientBuilder,
            VideoClientBuilder,
        )
        from videodl.videodl import VideoClient  # pylint: disable=import-outside-toplevel

        source_names = set(VideoClientBuilder.REGISTERED_MODULES)
        source_names.update(CommonVideoClientBuilder.REGISTERED_MODULES)
        source_names.add("WebMediaGrabber")
        client_config = {
            source_name: {
                "work_dir": str(output_dir),
                "disable_print": True,
            }
            for source_name in source_names
        }
        client = VideoClient(
            allowed_video_sources=[],
            init_video_clients_cfg=client_config,
            clients_threadings={},
            requests_overrides={},
        )
        video_infos = client.parsefromurl(url=url) or []
        valid_infos = [info for info in video_infos if info.with_valid_download_url]
        if not valid_infos:
            parser_errors = [clean_value(info.err_msg) for info in video_infos if info.err_msg]
            detail = parser_errors[0] if parser_errors else "没有找到可下载的视频资源"
            write_json(
                result_file,
                {
                    "status": "failed",
                    "error": f"无法解析这个链接：{detail}",
                },
            )
            return 2

        first_info = valid_infos[0]
        metadata = {
            "title": clean_value(first_info.title, 300),
            "source": clean_value(first_info.source, 120),
            "cover_url": clean_value(first_info.cover_url, 2000),
        }
        write_json(phase_file, {"status": "downloading", **metadata})
        downloaded_infos = download_video_infos(client, valid_infos)
        files = successful_files(output_dir, downloaded_infos)
        if not files:
            write_json(
                result_file,
                {
                    "status": "failed",
                    "error": "下载未生成有效文件，源视频可能已失效或受访问限制",
                    **metadata,
                },
            )
            return 3

        write_json(
            result_file,
            {"status": "completed", "files": files, **metadata},
        )
        return 0
    except Exception as error:  # The worker must always report a terminal state.
        write_json(
            result_file,
            {
                "status": "failed",
                "error": clean_value(error, 1000) or "下载进程意外退出",
                "traceback": traceback.format_exc(limit=8),
            },
        )
        return 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--phase-file", type=Path, required=True)
    parser.add_argument("--result-file", type=Path, required=True)
    arguments = parser.parse_args()
    raise SystemExit(
        run(
            arguments.url,
            arguments.output_dir.resolve(),
            arguments.phase_file.resolve(),
            arguments.result_file.resolve(),
        )
    )


if __name__ == "__main__":
    main()
