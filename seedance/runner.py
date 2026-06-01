from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.request import urlopen

from maas_seedance import MaasSeedanceClient

from .config import SeedanceSettings
from .logging_utils import get_backend_logger, safe_json, setup_project_logging
from .specs import load_spec, write_json
from .validator import SeedanceValidationError


@dataclass(slots=True)
class RunResult:
    run_dir: Path
    task_id: str
    status: str | None
    request: dict[str, Any]
    task_info: dict[str, Any]
    output_path: Path | None
    downloaded: bool
    video_encrypt: bool
    warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_dir": str(self.run_dir),
            "task_id": self.task_id,
            "status": self.status,
            "request": self.request,
            "task_info": self.task_info,
            "output_path": str(self.output_path) if self.output_path else None,
            "downloaded": self.downloaded,
            "video_encrypt": self.video_encrypt,
            "warnings": self.warnings,
        }


class SeedanceRunner:
    def __init__(self, settings: SeedanceSettings):
        setup_project_logging(settings.workspace_dir)
        self.settings = settings
        self.logger = get_backend_logger()
        self.index_path = self.settings.outputs_dir / "tasks_index.json"
        if not self.index_path.exists():
            self.index_path.write_text("[]", encoding="utf-8")

    def load_spec(self, path: str | Path) -> dict[str, Any]:
        return load_spec(path)

    def create_client(self, video_encrypt: bool) -> MaasSeedanceClient:
        self.logger.info("create_client base_url=%s model=%s video_encrypt=%s", self.settings.base_url, self.settings.model, video_encrypt)
        client = MaasSeedanceClient(
            maas_base_url=self.settings.base_url,
            maas_api_key=self.settings.require_api_key(),
            maas_model=self.settings.model,
            enable_video_encrypt=video_encrypt,
        )
        if video_encrypt:
            client.set_video_file_encrypt_key(
                public_key_path=str(self.settings.public_key_path),
                private_key_path=str(self.settings.private_key_path),
            )
        return client

    def create_task(self, spec: dict[str, Any], source: str | None = None) -> RunResult:
        run_dir = self._create_run_dir(spec.get("name", "seedance-job"))
        request = spec["request"]
        warnings = list(spec.get("warnings", []))
        self.logger.info(
            "create_task_start name=%s run_dir=%s source=%s wait=%s download=%s request=%s",
            spec.get("name", "seedance-job"),
            run_dir,
            source,
            spec.get("wait"),
            spec.get("download"),
            safe_json(request),
        )
        self._write_run_files(run_dir, spec=spec, request=request, source=source)

        client = self.create_client(bool(spec.get("video_encrypt", False)))
        try:
            task_id = client.create_video_generation_task(request)
        except Exception as exc:
            self.logger.exception("create_task_failed run_dir=%s error=%s", run_dir, exc)
            raise
        if not task_id:
            self.logger.error("create_task_empty_task_id run_dir=%s", run_dir)
            raise RuntimeError("create_video_generation_task returned empty task_id")

        created_at = self._now_iso()
        task_info = {"id": task_id, "status": "created", "created_at_local": created_at}
        write_json(run_dir / "task_init.json", task_info)
        record = {
            "task_id": task_id,
            "name": spec.get("name", "seedance-job"),
            "status": "created",
            "run_dir": str(run_dir),
            "created_at": created_at,
            "updated_at": created_at,
            "video_encrypt": bool(spec.get("video_encrypt", False)),
            "output_path": None,
            "source": source,
        }
        self._upsert_local_record(record)
        self.logger.info("create_task_success task_id=%s status=%s run_dir=%s", task_id, "created", run_dir)
        return RunResult(
            run_dir=run_dir,
            task_id=task_id,
            status="created",
            request=request,
            task_info=task_info,
            output_path=None,
            downloaded=False,
            video_encrypt=bool(spec.get("video_encrypt", False)),
            warnings=warnings,
        )

    def run_spec(self, spec: dict[str, Any], source: str | None = None) -> RunResult:
        self.logger.info("run_spec_start name=%s source=%s wait=%s", spec.get("name"), source, spec.get("wait"))
        result = self.create_task(spec, source=source)
        if spec.get("wait"):
            return self.watch_task(
                task_id=result.task_id,
                run_dir=result.run_dir,
                video_encrypt=result.video_encrypt,
                download=bool(spec.get("download", True)),
                poll_interval=int(spec.get("poll_interval", 10)),
                max_wait_seconds=int(spec.get("max_wait_seconds", 180)),
                output_filename=str(spec.get("output_filename", "output.mp4")),
                request=result.request,
                warnings=result.warnings,
            )
        return result

    def watch_task(
        self,
        task_id: str,
        run_dir: str | Path | None = None,
        *,
        video_encrypt: bool = False,
        download: bool = False,
        poll_interval: int = 10,
        max_wait_seconds: int = 180,
        output_filename: str = "output.mp4",
        request: dict[str, Any] | None = None,
        warnings: list[str] | None = None,
    ) -> RunResult:
        run_path = Path(run_dir).resolve() if run_dir else self.find_run_dir_for_task(task_id) or self._create_run_dir(task_id)
        run_path.mkdir(parents=True, exist_ok=True)
        self.logger.info(
            "watch_task_start task_id=%s run_dir=%s video_encrypt=%s download=%s poll_interval=%s max_wait_seconds=%s",
            task_id,
            run_path,
            video_encrypt,
            download,
            poll_interval,
            max_wait_seconds,
        )
        client = self.create_client(video_encrypt)
        deadline = time.time() + max_wait_seconds
        task_info: dict[str, Any] = {}
        while True:
            try:
                task_info = client.query_video_generation_task(task_id) or {}
            except Exception as exc:
                self.logger.exception("watch_task_query_failed task_id=%s run_dir=%s error=%s", task_id, run_path, exc)
                raise
            write_json(run_path / "task_latest.json", task_info)
            self.logger.info("watch_task_poll task_id=%s status=%s task_info=%s", task_id, task_info.get("status"), safe_json(task_info))
            self._upsert_local_record(
                {
                    "task_id": task_id,
                    "name": run_path.name,
                    "status": task_info.get("status", "unknown"),
                    "run_dir": str(run_path),
                    "updated_at": self._now_iso(),
                    "video_encrypt": video_encrypt,
                }
            )
            if task_info.get("status") in {"succeeded", "failed", "expired", "cancelled"}:
                break
            if time.time() >= deadline:
                break
            time.sleep(poll_interval)

        write_json(run_path / "task_final.json", task_info)
        downloaded = False
        output_path: Path | None = None
        if task_info.get("status") == "succeeded" and download:
            output_path = run_path / output_filename
            self.logger.info("download_video_start task_id=%s output_path=%s", task_id, output_path)
            try:
                downloaded = client.download_video(task_id, str(output_path))
            except Exception as exc:
                self.logger.exception("download_video_failed task_id=%s output_path=%s error=%s", task_id, output_path, exc)
                raise
            self.logger.info("download_video_done task_id=%s ok=%s output_path=%s", task_id, downloaded, output_path)
            self._download_extra_assets(task_info, run_path)

        self._upsert_local_record(
            {
                "task_id": task_id,
                "name": run_path.name,
                "status": task_info.get("status", "unknown"),
                "run_dir": str(run_path),
                "updated_at": self._now_iso(),
                "video_encrypt": video_encrypt,
                "output_path": str(output_path) if output_path and downloaded else None,
            }
        )

        self.logger.info("watch_task_done task_id=%s status=%s downloaded=%s output_path=%s", task_id, task_info.get("status"), downloaded, output_path)
        return RunResult(
            run_dir=run_path,
            task_id=task_id,
            status=task_info.get("status"),
            request=request or {},
            task_info=task_info,
            output_path=output_path if downloaded else None,
            downloaded=downloaded,
            video_encrypt=video_encrypt,
            warnings=warnings or [],
        )

    def query_task(self, task_id: str, *, video_encrypt: bool = False) -> dict[str, Any]:
        self.logger.info("query_task_start task_id=%s video_encrypt=%s", task_id, video_encrypt)
        client = self.create_client(video_encrypt)
        try:
            task_info = client.query_video_generation_task(task_id) or {}
        except Exception as exc:
            self.logger.exception("query_task_failed task_id=%s error=%s", task_id, exc)
            raise
        self.logger.info("query_task_done task_id=%s status=%s task_info=%s", task_id, task_info.get("status"), safe_json(task_info))
        run_dir = self.find_run_dir_for_task(task_id)
        if run_dir:
            write_json(run_dir / "task_latest.json", task_info)
            self._upsert_local_record(
                {
                    "task_id": task_id,
                    "name": run_dir.name,
                    "status": task_info.get("status", "unknown"),
                    "run_dir": str(run_dir),
                    "updated_at": self._now_iso(),
                    "video_encrypt": video_encrypt,
                }
            )
        return task_info

    def download_task(
        self,
        task_id: str,
        *,
        video_encrypt: bool = False,
        output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        self.logger.info("download_task_start task_id=%s video_encrypt=%s output_path=%s", task_id, video_encrypt, output_path)
        client = self.create_client(video_encrypt)
        run_dir = self.find_run_dir_for_task(task_id) or self._create_run_dir(task_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        final_output = Path(output_path).resolve() if output_path else run_dir / "output.mp4"
        try:
            ok = client.download_video(task_id, str(final_output))
            task_info = client.query_video_generation_task(task_id) or {}
        except Exception as exc:
            self.logger.exception("download_task_failed task_id=%s output_path=%s error=%s", task_id, final_output, exc)
            raise
        self.logger.info("download_task_done task_id=%s ok=%s status=%s output_path=%s", task_id, ok, task_info.get("status"), final_output)
        if ok:
            self._download_extra_assets(task_info, run_dir)
        self._upsert_local_record(
            {
                "task_id": task_id,
                "name": run_dir.name,
                "status": task_info.get("status", "unknown"),
                "run_dir": str(run_dir),
                "updated_at": self._now_iso(),
                "video_encrypt": video_encrypt,
                "output_path": str(final_output) if ok else None,
            }
        )
        return {
            "task_id": task_id,
            "ok": ok,
            "output_path": str(final_output),
            "task_info": task_info,
            "run_dir": str(run_dir),
        }

    def list_remote_tasks(
        self,
        *,
        page_num: int = 1,
        page_size: int = 10,
        status: str | None = None,
        task_ids: list[str] | None = None,
        model: str | None = None,
        video_encrypt: bool = False,
    ) -> dict[str, Any]:
        self.logger.info(
            "list_remote_tasks_start page_num=%s page_size=%s status=%s task_ids=%s model=%s video_encrypt=%s",
            page_num,
            page_size,
            status,
            task_ids,
            model,
            video_encrypt,
        )
        client = self.create_client(video_encrypt)
        try:
            result = client.query_video_generation_task_list(
                page_num=page_num,
                page_size=page_size,
                status=status,
                task_ids=task_ids,
                model=model,
            )
        except Exception as exc:
            self.logger.exception("list_remote_tasks_failed error=%s", exc)
            raise
        self.logger.info("list_remote_tasks_done result=%s", safe_json(result))
        return result

    def delete_task(self, task_id: str, *, video_encrypt: bool = False) -> dict[str, Any]:
        self.logger.info("delete_task_start task_id=%s video_encrypt=%s", task_id, video_encrypt)
        client = self.create_client(video_encrypt)
        try:
            ok = client.delete_video_generation_task(task_id)
        except Exception as exc:
            self.logger.exception("delete_task_failed task_id=%s error=%s", task_id, exc)
            raise
        self.logger.info("delete_task_done task_id=%s ok=%s", task_id, ok)
        self._upsert_local_record(
            {
                "task_id": task_id,
                "status": "deleted" if ok else "delete_failed",
                "updated_at": self._now_iso(),
                "video_encrypt": video_encrypt,
            }
        )
        return {"task_id": task_id, "ok": bool(ok)}

    def list_local_tasks(self) -> list[dict[str, Any]]:
        try:
            items = json.loads(self.index_path.read_text(encoding="utf-8"))
        except Exception:
            items = []
        if not isinstance(items, list):
            items = []
        return sorted(items, key=lambda x: (x.get("updated_at") or "", x.get("created_at") or ""), reverse=True)

    def find_local_record(self, task_id: str) -> dict[str, Any] | None:
        for item in self.list_local_tasks():
            if item.get("task_id") == task_id:
                return item
        return None

    def find_run_dir_for_task(self, task_id: str) -> Path | None:
        record = self.find_local_record(task_id)
        if record and record.get("run_dir"):
            return Path(record["run_dir"])
        return None

    def _write_run_files(self, run_dir: Path, *, spec: dict[str, Any], request: dict[str, Any], source: str | None) -> None:
        write_json(run_dir / "spec_normalized.json", spec)
        write_json(run_dir / "request.json", request)
        write_json(run_dir / "settings.json", self.settings.to_public_dict())
        if source:
            (run_dir / "source_spec.txt").write_text(source, encoding="utf-8")

    def _create_run_dir(self, name: str) -> Path:
        slug = self._slugify(name)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_dir = self.settings.outputs_dir / f"{timestamp}_{slug}"
        run_dir.mkdir(parents=True, exist_ok=True)
        return run_dir

    def _download_extra_assets(self, task_info: dict[str, Any], run_dir: Path) -> None:
        content = task_info.get("content")
        if not isinstance(content, dict):
            return
        for key, value in content.items():
            if not isinstance(value, str) or not value.startswith(("http://", "https://")):
                continue
            if key == "video_url":
                continue
            ext = self._guess_ext_from_url(value) or ".bin"
            filename = f"{key}{ext}"
            target = run_dir / filename
            if target.exists():
                continue
            try:
                self.logger.info("download_extra_asset_start key=%s url=%s target=%s", key, value, target)
                with urlopen(value) as resp, target.open("wb") as f:
                    shutil.copyfileobj(resp, f)
                self.logger.info("download_extra_asset_done key=%s target=%s", key, target)
            except Exception as exc:
                self.logger.warning("download_extra_asset_failed key=%s url=%s target=%s error=%s", key, value, target, exc)

    def _upsert_local_record(self, record: dict[str, Any]) -> None:
        items = self.list_local_tasks()
        task_id = record.get("task_id")
        updated = False
        for existing in items:
            if task_id and existing.get("task_id") == task_id:
                existing.update({k: v for k, v in record.items() if v is not None})
                updated = True
                break
        if not updated:
            items.append(record)
        self.index_path.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def _slugify(value: str) -> str:
        cleaned = re.sub(r"[^\w\-]+", "-", value.strip().lower())
        cleaned = re.sub(r"-+", "-", cleaned).strip("-")
        return cleaned or "seedance-job"

    @staticmethod
    def _now_iso() -> str:
        return datetime.now().isoformat(timespec="seconds")

    @staticmethod
    def _guess_ext_from_url(url: str) -> str | None:
        match = re.search(r"(\.[a-zA-Z0-9]{2,5})(?:\?|$)", url)
        return match.group(1) if match else None
