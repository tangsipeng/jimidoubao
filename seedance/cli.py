from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .config import SeedanceSettings
from .runner import SeedanceRunner
from .specs import normalize_spec
from .validator import SeedanceValidationError
from webapp.app import run_server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Seedance CLI")
    parser.add_argument("--env-file", default=".env")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="从 spec 文件运行任务")
    run_p.add_argument("--spec", required=True)
    run_p.add_argument("--wait", action=argparse.BooleanOptionalAction, default=None)
    run_p.add_argument("--download", action=argparse.BooleanOptionalAction, default=None)

    create_p = sub.add_parser("create", help="仅创建任务")
    create_p.add_argument("--spec", required=True)

    watch_p = sub.add_parser("watch", help="轮询任务")
    watch_p.add_argument("--task-id", required=True)
    watch_p.add_argument("--video-encrypt", action=argparse.BooleanOptionalAction, default=None)
    watch_p.add_argument("--download", action=argparse.BooleanOptionalAction, default=True)
    watch_p.add_argument("--poll-interval", type=int, default=10)
    watch_p.add_argument("--max-wait-seconds", type=int, default=180)
    watch_p.add_argument("--output-filename", default="output.mp4")

    show_p = sub.add_parser("show", help="查询单个任务")
    show_p.add_argument("--task-id", required=True)
    show_p.add_argument("--video-encrypt", action=argparse.BooleanOptionalAction, default=None)

    download_p = sub.add_parser("download", help="下载任务结果")
    download_p.add_argument("--task-id", required=True)
    download_p.add_argument("--video-encrypt", action=argparse.BooleanOptionalAction, default=None)
    download_p.add_argument("--output")

    list_p = sub.add_parser("list", help="列出任务")
    list_p.add_argument("--remote", action="store_true")
    list_p.add_argument("--status")
    list_p.add_argument("--page-num", type=int, default=1)
    list_p.add_argument("--page-size", type=int, default=10)
    list_p.add_argument("--task-id", action="append", dest="task_ids")

    delete_p = sub.add_parser("delete", help="删除远端任务")
    delete_p.add_argument("--task-id", required=True)
    delete_p.add_argument("--video-encrypt", action=argparse.BooleanOptionalAction, default=None)

    serve_p = sub.add_parser("serve", help="启动本地测试页面")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8765)

    return parser


def load_runner(env_file: str) -> SeedanceRunner:
    settings = SeedanceSettings.from_env(env_file=env_file)
    settings.require_api_key()
    return SeedanceRunner(settings)


def _resolve_video_encrypt(runner: SeedanceRunner, task_id: str, flag: bool | None) -> bool:
    if flag is not None:
        return flag
    record = runner.find_local_record(task_id)
    if record and record.get("video_encrypt") is not None:
        return bool(record.get("video_encrypt"))
    return False


def _load_spec_from_path(runner: SeedanceRunner, path: str | Path) -> dict[str, Any]:
    return runner.load_spec(path)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "serve":
            settings = SeedanceSettings.from_env(env_file=args.env_file)
            settings.require_api_key()
            run_server(settings, host=args.host, port=args.port)
            return 0

        runner = load_runner(args.env_file)

        if args.command == "run":
            spec = _load_spec_from_path(runner, args.spec)
            if args.wait is not None:
                spec["wait"] = args.wait
            if args.download is not None:
                spec["download"] = args.download
            result = runner.run_spec(spec, source=str(Path(args.spec).resolve()))
            print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
            return 0

        if args.command == "create":
            spec = _load_spec_from_path(runner, args.spec)
            spec["wait"] = False
            result = runner.create_task(spec, source=str(Path(args.spec).resolve()))
            print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
            return 0

        if args.command == "watch":
            video_encrypt = _resolve_video_encrypt(runner, args.task_id, args.video_encrypt)
            record = runner.find_local_record(args.task_id)
            result = runner.watch_task(
                task_id=args.task_id,
                run_dir=record.get("run_dir") if record else None,
                video_encrypt=video_encrypt,
                download=args.download,
                poll_interval=args.poll_interval,
                max_wait_seconds=args.max_wait_seconds,
                output_filename=args.output_filename,
            )
            print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
            return 0

        if args.command == "show":
            video_encrypt = _resolve_video_encrypt(runner, args.task_id, args.video_encrypt)
            result = runner.query_task(args.task_id, video_encrypt=video_encrypt)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0

        if args.command == "download":
            video_encrypt = _resolve_video_encrypt(runner, args.task_id, args.video_encrypt)
            result = runner.download_task(args.task_id, video_encrypt=video_encrypt, output_path=args.output)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0

        if args.command == "list":
            if args.remote:
                result = runner.list_remote_tasks(
                    page_num=args.page_num,
                    page_size=args.page_size,
                    status=args.status,
                    task_ids=args.task_ids,
                )
            else:
                result = runner.list_local_tasks()
                if args.status:
                    result = [item for item in result if item.get("status") == args.status]
                if args.task_ids:
                    wanted = set(args.task_ids)
                    result = [item for item in result if item.get("task_id") in wanted]
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0

        if args.command == "delete":
            video_encrypt = _resolve_video_encrypt(runner, args.task_id, args.video_encrypt)
            result = runner.delete_task(args.task_id, video_encrypt=video_encrypt)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0

        parser.error("unknown command")
        return 2

    except SeedanceValidationError as exc:
        print(f"VALIDATION_ERROR: {exc}")
        return 2
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
