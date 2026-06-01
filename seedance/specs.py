from __future__ import annotations

import base64
import copy
import json
import mimetypes
from pathlib import Path
from typing import Any

from .validator import SeedanceValidationError, validate_request

try:
    import yaml  # type: ignore
except Exception:  # pragma: no cover
    yaml = None

CONTROL_KEYS = {
    "name",
    "video_encrypt",
    "wait",
    "download",
    "poll_interval",
    "max_wait_seconds",
    "output_filename",
    "request",
}


def load_spec(path: str | Path) -> dict[str, Any]:
    spec_path = Path(path).resolve()
    raw = spec_path.read_text(encoding="utf-8")
    suffix = spec_path.suffix.lower()
    if suffix == ".json":
        data = json.loads(raw)
    elif suffix in {".yaml", ".yml"}:
        if yaml is None:
            raise SeedanceValidationError("读取 YAML 需要先安装 PyYAML")
        data = yaml.safe_load(raw)
    else:
        raise SeedanceValidationError("任务文件仅支持 .json / .yaml / .yml")
    return normalize_spec(data, base_dir=spec_path.parent)


def normalize_spec(spec: dict[str, Any], base_dir: str | Path | None = None) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise SeedanceValidationError("spec 必须是对象")

    base_dir = Path(base_dir or ".").resolve()
    if "request" in spec:
        request = spec.get("request")
        options = {k: v for k, v in spec.items() if k != "request"}
    else:
        request = {k: v for k, v in spec.items() if k not in CONTROL_KEYS}
        options = {k: v for k, v in spec.items() if k in CONTROL_KEYS and k != "request"}

    normalized_request = normalize_request(request, base_dir=base_dir)
    warnings = validate_request(normalized_request)

    normalized = {
        "name": options.get("name") or "seedance-job",
        "video_encrypt": bool(options.get("video_encrypt", False)),
        "wait": bool(options.get("wait", False)),
        "download": bool(options.get("download", True)),
        "poll_interval": int(options.get("poll_interval", 10)),
        "max_wait_seconds": int(options.get("max_wait_seconds", 180)),
        "output_filename": str(options.get("output_filename", "output.mp4")),
        "request": normalized_request,
        "warnings": warnings,
    }
    return normalized


def normalize_request(request: dict[str, Any], base_dir: str | Path | None = None) -> dict[str, Any]:
    if not isinstance(request, dict):
        raise SeedanceValidationError("request 必须是对象")
    base_dir = Path(base_dir or ".").resolve()
    request_copy = copy.deepcopy(request)
    content = request_copy.get("content")
    if not isinstance(content, list):
        raise SeedanceValidationError("request.content 必须是数组")
    request_copy["content"] = [normalize_content_item(item, base_dir=base_dir) for item in content]
    return request_copy


def normalize_content_item(item: dict[str, Any], base_dir: Path) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise SeedanceValidationError("content item 必须是对象")

    item_type = item.get("type")
    if item_type == "text":
        return {"type": "text", "text": str(item.get("text", "")).strip()}

    if item_type in {"image_url", "video_url", "audio_url"}:
        block = item.get(item_type)
        role = item.get("role")
        if block is None and "url" in item:
            block = {"url": item.get("url")}
        if isinstance(block, str):
            block = {"url": block}
        if not isinstance(block, dict):
            raise SeedanceValidationError(f"{item_type} 需要提供 url")
        url = coerce_media_reference(item_type, block.get("url"), base_dir)
        normalized = {
            "type": item_type,
            item_type: {"url": url},
        }
        if role is None and isinstance(block.get("role"), str):
            role = block.get("role")
        if role is not None:
            normalized["role"] = role
        return normalized

    raise SeedanceValidationError(f"不支持的 content.type: {item_type}")


def coerce_media_reference(item_type: str, value: Any, base_dir: Path) -> str:
    url = str(value or "").strip()
    if not url:
        raise SeedanceValidationError(f"{item_type}.url 不能为空")

    if url.startswith(("http://", "https://", "asset://", "data:")):
        return url

    candidate = Path(url).expanduser()
    if not candidate.is_absolute():
        candidate = (base_dir / candidate).resolve()

    if candidate.exists():
        if item_type == "video_url":
            raise SeedanceValidationError("本地 video_url 暂不自动上传，请提供公网 URL 或 asset:// 素材 ID")
        mime_type, _ = mimetypes.guess_type(candidate.name)
        if not mime_type:
            if item_type == "image_url":
                mime_type = "image/png"
            elif item_type == "audio_url":
                mime_type = "audio/mpeg"
        encoded = base64.b64encode(candidate.read_bytes()).decode("utf-8")
        return f"data:{mime_type};base64,{encoded}"

    if url.startswith(("./", "../", "/")) or "/" in url or "\\" in url:
        raise SeedanceValidationError(f"本地文件不存在: {url}")
    return url


def merge_spec_overrides(spec: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(spec)
    for key, value in overrides.items():
        if value is None:
            continue
        merged[key] = value
    return merged


def write_json(path: str | Path, data: Any) -> None:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
