from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from flask import Flask, abort, flash, g, redirect, render_template, request, send_file, url_for
from markupsafe import Markup, escape
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from seedance.config import SeedanceSettings
from seedance.logging_utils import get_web_logger, safe_json, setup_project_logging
from seedance.runner import SeedanceRunner
from seedance.specs import normalize_spec
from seedance.validator import SeedanceValidationError

DEFAULT_PROMPT = "第一人称视角果茶广告：阳光下将一杯苹果果茶举到镜头前，冰块清脆碰撞，画面清新明亮，适合社交媒体短视频。"
DEFAULT_IMAGES = [
    "https://ark-project.tos-cn-beijing.volces.com/doc_image/r2v_tea_pic1.jpg",
    "https://ark-project.tos-cn-beijing.volces.com/doc_image/r2v_tea_pic2.jpg",
]
DEFAULT_VIDEOS = [
    "https://ark-project.tos-cn-beijing.volces.com/doc_video/r2v_tea_video1.mp4",
]
DEFAULT_AUDIO = "https://ark-project.tos-cn-beijing.volces.com/doc_audio/r2v_tea_audio1.mp3"
ALLOWED_RATIOS = ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "adaptive"]
ALLOWED_RESOLUTIONS = ["720p", "480p"]


def create_app(settings: SeedanceSettings) -> Flask:
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    setup_project_logging(settings.workspace_dir)
    app.secret_key = os.getenv("FLASK_SECRET_KEY", "seedance-dev-secret")
    app.config["SETTINGS"] = settings
    app.config["RUNNER"] = SeedanceRunner(settings)

    @app.before_request
    def log_request_start() -> None:
        g.request_started_at = time.perf_counter()
        get_web_logger().info(
            "request_start method=%s path=%s remote_addr=%s args=%s form_keys=%s file_keys=%s",
            request.method,
            request.path,
            request.remote_addr,
            safe_json(request.args.to_dict(flat=False)),
            sorted(request.form.keys()) if request.form else [],
            sorted(request.files.keys()) if request.files else [],
        )

    @app.after_request
    def log_request_end(response):
        started_at = getattr(g, "request_started_at", None)
        duration_ms = (time.perf_counter() - started_at) * 1000 if started_at else None
        get_web_logger().info(
            "request_end method=%s path=%s status=%s duration_ms=%.2f",
            request.method,
            request.path,
            response.status_code,
            duration_ms or 0,
        )
        return response

    @app.teardown_request
    def log_request_exception(exc: Exception | None) -> None:
        if exc is None:
            return
        get_web_logger().exception(
            "request_exception method=%s path=%s remote_addr=%s error=%s",
            request.method,
            request.path,
            request.remote_addr,
            exc,
        )

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        return {
            "settings_info": settings.to_public_dict(),
            "job_templates": list_job_templates(settings),
            "allowed_ratios": ALLOWED_RATIOS,
            "allowed_resolutions": ALLOWED_RESOLUTIONS,
        }

    @app.template_filter("basename")
    def basename_filter(value: str) -> str:
        return Path(value).name if value else ""

    @app.template_filter("prettyjson")
    def prettyjson_filter(value: Any) -> Markup:
        if isinstance(value, str):
            return Markup(escape(value))
        return Markup(escape(json.dumps(value, indent=2, ensure_ascii=False)))

    @app.route("/")
    def dashboard():
        runner = get_runner(app)
        template_name = request.args.get("template", "")
        form_data = build_form_data(settings, template_name)
        tasks = build_task_rows(runner)
        recent_success = next((task for task in tasks if task.get("status") == "succeeded" and task.get("output_exists")), None)
        return render_template(
            "dashboard.html",
            page_title="Seedance Dashboard",
            form_data=form_data,
            tasks=tasks,
            selected_template=template_name,
            recent_success=recent_success,
        )

    @app.route("/replicate")
    def replicate_page():
        runner = get_runner(app)
        form_data = build_replicate_form_data(settings)
        tasks = build_task_rows(runner)
        recent_success = next((task for task in tasks if task.get("status") == "succeeded" and task.get("output_exists")), None)
        return render_template(
            "replicate.html",
            page_title="爆款复刻",
            form_data=form_data,
            tasks=tasks,
            recent_success=recent_success,
        )

    @app.route("/tasks")
    def tasks_page():
        runner = get_runner(app)
        status = request.args.get("status", "").strip()
        keyword = request.args.get("q", "").strip()
        tasks = build_task_rows(runner, limit=200)
        if status:
            tasks = [task for task in tasks if (task.get("status") or "") == status]
        if keyword:
            tasks = [
                task for task in tasks
                if keyword.lower() in (task.get("task_id", "") + " " + task.get("name", "") + " " + task.get("run_dir_name", "")).lower()
            ]
        return render_template(
            "tasks.html",
            page_title="任务列表",
            tasks=tasks,
            filter_status=status,
            filter_keyword=keyword,
        )

    @app.post("/tasks")
    def create_task():
        runner = get_runner(app)
        try:
            spec = build_spec_from_form(request.form, request.files, settings)
            action = request.form.get("action", "create")
            if action == "run":
                spec["wait"] = True
                spec["download"] = True
                result = runner.run_spec(spec)
                flash(f"任务已完成处理：{result.task_id}，状态：{result.status}", "success")
            else:
                spec["wait"] = False
                result = runner.create_task(spec)
                flash(f"任务已创建：{result.task_id}", "success")
            return redirect(url_for("task_detail", task_id=result.task_id))
        except SeedanceValidationError as exc:
            flash(f"参数校验失败：{exc}", "error")
        except Exception as exc:
            flash(f"创建任务失败：{exc}", "error")
        form_data = merge_form_defaults(build_form_data(settings), request.form)
        tasks = build_task_rows(runner)
        return render_template(
            "dashboard.html",
            page_title="Seedance Dashboard",
            form_data=form_data,
            tasks=tasks,
            selected_template="",
            recent_success=next((task for task in tasks if task.get("status") == "succeeded" and task.get("output_exists")), None),
        ), 400

    @app.route("/tasks/<task_id>")
    def task_detail(task_id: str):
        runner = get_runner(app)
        bundle = load_task_bundle(runner, task_id)
        if not bundle:
            abort(404)
        return render_template(
            "task_detail.html",
            page_title=f"Task {task_id}",
            task=bundle,
            tasks=build_task_rows(runner),
        )

    @app.post("/tasks/<task_id>/refresh")
    def refresh_task(task_id: str):
        runner = get_runner(app)
        try:
            runner.query_task(task_id, video_encrypt=resolve_video_encrypt(runner, task_id))
            flash(f"已刷新任务状态：{task_id}", "success")
        except Exception as exc:
            flash(f"刷新失败：{exc}", "error")
        return redirect(url_for("task_detail", task_id=task_id))

    @app.get("/api/tasks/<task_id>")
    def api_task_detail(task_id: str):
        runner = get_runner(app)
        bundle = load_task_bundle(runner, task_id)
        if not bundle:
            abort(404)
        return {
            "task_id": task_id,
            "status": bundle.get("status"),
            "task_info": bundle.get("task_info", {}),
            "output_rel_path": bundle.get("output_rel_path"),
            "record": bundle.get("record"),
        }

    @app.post("/tasks/<task_id>/watch")
    def watch_task(task_id: str):
        runner = get_runner(app)
        record = runner.find_local_record(task_id)
        try:
            result = runner.watch_task(
                task_id=task_id,
                run_dir=record.get("run_dir") if record else None,
                video_encrypt=resolve_video_encrypt(runner, task_id),
                download=True,
                poll_interval=int(request.form.get("poll_interval", 10) or 10),
                max_wait_seconds=int(request.form.get("max_wait_seconds", 180) or 180),
                output_filename=request.form.get("output_filename", "output.mp4") or "output.mp4",
            )
            flash(f"轮询完成：{task_id}，状态：{result.status}", "success")
        except Exception as exc:
            flash(f"轮询失败：{exc}", "error")
        return redirect(url_for("task_detail", task_id=task_id))

    @app.post("/tasks/<task_id>/download")
    def download_task(task_id: str):
        runner = get_runner(app)
        try:
            result = runner.download_task(task_id, video_encrypt=resolve_video_encrypt(runner, task_id))
            flash(f"下载结果：{'成功' if result.get('ok') else '失败'}", "success" if result.get("ok") else "error")
        except Exception as exc:
            flash(f"下载失败：{exc}", "error")
        return redirect(url_for("task_detail", task_id=task_id))

    @app.post("/tasks/<task_id>/delete")
    def delete_task(task_id: str):
        runner = get_runner(app)
        try:
            result = runner.delete_task(task_id, video_encrypt=resolve_video_encrypt(runner, task_id))
            flash(f"远端删除结果：{'成功' if result.get('ok') else '失败'}", "success" if result.get("ok") else "error")
        except Exception as exc:
            flash(f"删除失败：{exc}", "error")
        return redirect(url_for("task_detail", task_id=task_id))

    @app.route("/files/<path:relative_path>")
    def files(relative_path: str):
        target = safe_workspace_path(settings.workspace_dir, relative_path)
        if not target.exists() or not target.is_file():
            abort(404)
        return send_file(target)

    @app.get("/api/tasks")
    def api_tasks():
        runner = get_runner(app)
        return build_task_rows(runner)

    return app


def run_server(settings: SeedanceSettings, host: str = "127.0.0.1", port: int = 8765) -> None:
    app = create_app(settings)
    print(f"Seedance Flask app running at http://{host}:{port}")
    app.run(host=host, port=port, debug=False)


def get_runner(app: Flask) -> SeedanceRunner:
    return app.config["RUNNER"]


def resolve_video_encrypt(runner: SeedanceRunner, task_id: str) -> bool:
    record = runner.find_local_record(task_id)
    return bool(record.get("video_encrypt")) if record else False


def list_job_templates(settings: SeedanceSettings) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for path in sorted(settings.jobs_dir.glob("*.y*ml")):
        items.append({"name": path.stem, "filename": path.name})
    return items


def build_form_data(settings: SeedanceSettings, template_name: str = "") -> dict[str, Any]:
    data = {
        "name": "seedance-job",
        "mode": "text",
        "prompt": DEFAULT_PROMPT,
        "duration": 5,
        "ratio": "16:9",
        "resolution": "720p",
        "generate_audio": False,
        "watermark": False,
        "video_encrypt": False,
        "return_last_frame": False,
        "first_frame": "",
        "last_frame": "",
        "reference_audio": DEFAULT_AUDIO,
        "reference_images": "\n".join(DEFAULT_IMAGES),
        "reference_videos": "\n".join(DEFAULT_VIDEOS),
        "first_frame_upload_name": "",
        "last_frame_upload_name": "",
        "reference_image_upload_names": "",
        "reference_audio_upload_name": "",
        "poll_interval": 10,
        "max_wait_seconds": 180,
        "output_filename": "output.mp4",
        "service_tier": "",
        "execution_expires_after": 172800,
        "callback_url": "",
        "seed": -1,
        "frames": "",
    }
    if template_name:
        template_path = settings.jobs_dir / template_name
        if not template_path.exists() and not template_name.endswith(('.yaml', '.yml')):
            for suffix in ('.yaml', '.yml'):
                candidate = settings.jobs_dir / f"{template_name}{suffix}"
                if candidate.exists():
                    template_path = candidate
                    break
        if template_path.exists():
            from seedance.runner import SeedanceRunner
            spec = SeedanceRunner(settings).load_spec(template_path)
            data.update(spec_to_form_data(spec))
    return data


def build_replicate_form_data(settings: SeedanceSettings) -> dict[str, Any]:
    data = build_form_data(settings)
    data.update({
        "name": "viral-replicate",
        "mode": "multimodal",
        "prompt": (
            "参考原视频的镜头节奏、构图、人物动作和爆款短视频叙事方式，"
            "围绕商品卖点生成一条可用于 TikTok/Reels 的竖屏复刻改编视频。"
            "要求不照搬原内容，画面自然真实，突出商品使用场景和转化卖点。"
        ),
        "duration": 5,
        "ratio": "9:16",
        "resolution": "480p",
        "generate_audio": True,
        "reference_images": "",
        "reference_videos": "",
        "reference_audio": "",
        "product_link": "",
        "product_name": "",
        "target_audience": "",
        "target_market": "",
        "primary_selling_point": "",
        "secondary_selling_point": "",
    })
    return data


def enrich_replicate_prompt(base_prompt: str, form: Any) -> str:
    parts = [base_prompt.strip()]
    product_link = str(form.get("product_link", "")).strip()
    product_name = str(form.get("product_name", "")).strip()
    target_audience = str(form.get("target_audience", "")).strip()
    target_market = str(form.get("target_market", "")).strip()
    primary = str(form.get("primary_selling_point", "")).strip()
    secondary = str(form.get("secondary_selling_point", "")).strip()
    if product_name:
        parts.append(f"商品名称：{product_name}")
    if product_link:
        parts.append(f"商品链接：{product_link}")
    if target_audience:
        parts.append(f"目标人群：{target_audience}")
    if target_market:
        parts.append(f"目标市场：{target_market}")
    if primary:
        parts.append(f"主要卖点：{primary}")
    if secondary:
        parts.append(f"次要卖点：{secondary}")
    parts.append("输出要求：竖屏短视频、节奏强、前三秒吸引注意力、商品出镜清晰、适合电商转化。")
    return "\n".join(part for part in parts if part)


def merge_form_defaults(defaults: dict[str, Any], form: Any) -> dict[str, Any]:
    merged = dict(defaults)
    for key in defaults.keys():
        if key in {"generate_audio", "watermark", "video_encrypt", "return_last_frame"}:
            merged[key] = key in form
        elif key in form:
            merged[key] = form.get(key)
    return merged


def build_spec_from_form(form: Any, files: Any, settings: SeedanceSettings) -> dict[str, Any]:
    def get(name: str, default: str = "") -> str:
        return str(form.get(name, default)).strip()

    def get_bool(name: str) -> bool:
        return name in form

    def get_int(name: str, default: int | None = None) -> int | None:
        raw = get(name, "")
        if raw == "":
            return default
        return int(raw)

    mode = get("mode", "text")
    content: list[dict[str, Any]] = []
    prompt = get("prompt")
    if get("replicate_mode") == "1":
        prompt = enrich_replicate_prompt(prompt, form)
    if prompt:
        content.append({"type": "text", "text": prompt})

    if mode == "first_last_frame":
        first_frame = get("first_frame") or save_upload(files.get("first_frame_file"), settings, "image")
        last_frame = get("last_frame") or save_upload(files.get("last_frame_file"), settings, "image")
        if first_frame:
            content.append({"type": "image_url", "role": "first_frame", "url": first_frame})
        if last_frame:
            content.append({"type": "image_url", "role": "last_frame", "url": last_frame})
    elif mode == "multimodal":
        uploaded_images = save_uploads(files.getlist("reference_image_files"), settings, "image")
        image_values = split_lines(get("reference_images")) + uploaded_images
        for item in image_values:
            content.append({"type": "image_url", "role": "reference_image", "url": item})
        for item in split_lines(get("reference_videos")):
            content.append({"type": "video_url", "role": "reference_video", "url": item})
        ref_audio = get("reference_audio") or save_upload(files.get("reference_audio_file"), settings, "audio")
        if ref_audio:
            content.append({"type": "audio_url", "role": "reference_audio", "url": ref_audio})

    request_payload: dict[str, Any] = {
        "content": content,
        "generate_audio": get_bool("generate_audio"),
        "ratio": get("ratio", "16:9"),
        "resolution": get("resolution", "720p"),
        "watermark": get_bool("watermark"),
        "return_last_frame": get_bool("return_last_frame"),
    }
    duration = get_int("duration", 5)
    if duration is not None:
        request_payload["duration"] = duration
    frames = get_int("frames", None)
    if frames is not None:
        request_payload["frames"] = frames
    seed = get_int("seed", None)
    if seed is not None:
        request_payload["seed"] = seed
    expires_after = get_int("execution_expires_after", None)
    if expires_after is not None:
        request_payload["execution_expires_after"] = expires_after
    callback_url = get("callback_url")
    if callback_url:
        request_payload["callback_url"] = callback_url
    service_tier = get("service_tier", "")
    if service_tier:
        request_payload["service_tier"] = service_tier

    spec = {
        "name": get("name", "seedance-job"),
        "video_encrypt": get_bool("video_encrypt"),
        "wait": False,
        "download": True,
        "poll_interval": get_int("poll_interval", 10) or 10,
        "max_wait_seconds": get_int("max_wait_seconds", 180) or 180,
        "output_filename": get("output_filename", "output.mp4") or "output.mp4",
        "request": request_payload,
    }
    return normalize_spec(spec, base_dir=settings.workspace_dir)


def spec_to_form_data(spec: dict[str, Any]) -> dict[str, Any]:
    request_payload = spec.get("request", {})
    content = request_payload.get("content", [])
    mode = "text"
    text_parts: list[str] = []
    first_frame = ""
    last_frame = ""
    ref_images: list[str] = []
    ref_videos: list[str] = []
    ref_audio = ""
    for item in content:
        if item.get("type") == "text":
            text_parts.append(item.get("text", ""))
        elif item.get("type") == "image_url":
            role = item.get("role")
            url = item.get("image_url", {}).get("url", "")
            if role == "first_frame":
                mode = "first_last_frame"
                first_frame = url
            elif role == "last_frame":
                mode = "first_last_frame"
                last_frame = url
            elif role == "reference_image":
                mode = "multimodal"
                ref_images.append(url)
        elif item.get("type") == "video_url":
            mode = "multimodal"
            ref_videos.append(item.get("video_url", {}).get("url", ""))
        elif item.get("type") == "audio_url":
            mode = "multimodal"
            ref_audio = item.get("audio_url", {}).get("url", "")
    return {
        "name": spec.get("name", "seedance-job"),
        "mode": mode,
        "prompt": "\n".join(part for part in text_parts if part),
        "duration": request_payload.get("duration", 5),
        "ratio": request_payload.get("ratio", "16:9"),
        "resolution": request_payload.get("resolution", "720p"),
        "generate_audio": bool(request_payload.get("generate_audio", False)),
        "watermark": bool(request_payload.get("watermark", False)),
        "video_encrypt": bool(spec.get("video_encrypt", False)),
        "return_last_frame": bool(request_payload.get("return_last_frame", False)),
        "first_frame": first_frame,
        "last_frame": last_frame,
        "reference_audio": ref_audio,
        "reference_images": "\n".join(ref_images),
        "reference_videos": "\n".join(ref_videos),
        "poll_interval": spec.get("poll_interval", 10),
        "max_wait_seconds": spec.get("max_wait_seconds", 180),
        "output_filename": spec.get("output_filename", "output.mp4"),
        "service_tier": request_payload.get("service_tier", ""),
        "execution_expires_after": request_payload.get("execution_expires_after", 172800),
        "callback_url": request_payload.get("callback_url", ""),
        "seed": request_payload.get("seed", -1),
        "frames": request_payload.get("frames", ""),
    }


def split_lines(value: str) -> list[str]:
    return [line.strip() for line in value.splitlines() if line.strip()]


def build_task_rows(runner: SeedanceRunner, limit: int = 50) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in runner.list_local_tasks()[:limit]:
        output_path = item.get("output_path")
        output_exists = bool(output_path and Path(output_path).exists())
        output_rel_path = None
        if output_exists:
            output_rel_path = str(Path(output_path).relative_to(runner.settings.workspace_dir))
        rows.append(
            {
                **item,
                "output_exists": output_exists,
                "output_rel_path": output_rel_path,
                "run_dir_name": Path(item.get("run_dir", "")).name if item.get("run_dir") else "",
            }
        )
    return rows


def load_task_bundle(runner: SeedanceRunner, task_id: str) -> dict[str, Any] | None:
    record = runner.find_local_record(task_id)
    if not record:
        return None
    run_dir = Path(record["run_dir"]) if record.get("run_dir") else None
    artifacts: list[dict[str, Any]] = []
    data_files: dict[str, Any] = {}
    if run_dir and run_dir.exists():
        for name in ["request.json", "spec_normalized.json", "task_init.json", "task_latest.json", "task_final.json", "settings.json"]:
            path = run_dir / name
            if path.exists():
                try:
                    data_files[name] = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    data_files[name] = path.read_text(encoding="utf-8")
        for path in sorted(run_dir.iterdir()):
            if path.is_file():
                artifacts.append(
                    {
                        "name": path.name,
                        "size": path.stat().st_size,
                        "rel_path": str(path.relative_to(runner.settings.workspace_dir)),
                        "is_video": path.suffix.lower() == ".mp4",
                        "is_image": path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"},
                    }
                )
    task_info = data_files.get("task_final.json") or data_files.get("task_latest.json") or data_files.get("task_init.json") or {}
    status = task_info.get("status") or record.get("status")
    output_path = record.get("output_path")
    output_rel_path = None
    if output_path and Path(output_path).exists():
        output_rel_path = str(Path(output_path).relative_to(runner.settings.workspace_dir))
    return {
        "record": record,
        "run_dir": str(run_dir) if run_dir else None,
        "status": status,
        "task_info": task_info,
        "data_files": data_files,
        "artifacts": artifacts,
        "output_rel_path": output_rel_path,
        "auto_refresh": status in {"created", "queued", "running"},
    }


def safe_workspace_path(workspace_dir: Path, relative_path: str) -> Path:
    target = (workspace_dir / relative_path).resolve()
    target.relative_to(workspace_dir)
    return target


def save_upload(file_storage: FileStorage | None, settings: SeedanceSettings, kind: str) -> str:
    if not file_storage or not file_storage.filename:
        return ""
    filename = secure_filename(file_storage.filename)
    suffix = Path(filename).suffix.lower()
    if kind == "image" and suffix not in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".gif"}:
        raise SeedanceValidationError(f"上传图片格式不支持: {suffix or 'unknown'}")
    if kind == "audio" and suffix not in {".mp3", ".wav"}:
        raise SeedanceValidationError(f"上传音频格式不支持: {suffix or 'unknown'}")
    token = secrets.token_hex(6)
    target = settings.uploads_dir / f"{kind}_{token}{suffix}"
    file_storage.save(target)
    return str(target)


def save_uploads(file_list: list[FileStorage], settings: SeedanceSettings, kind: str) -> list[str]:
    saved: list[str] = []
    for item in file_list or []:
        path = save_upload(item, settings, kind)
        if path:
            saved.append(path)
    return saved
