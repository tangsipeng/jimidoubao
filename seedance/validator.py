from __future__ import annotations

from typing import Any


class SeedanceValidationError(ValueError):
    pass


ALLOWED_RATIOS = {"16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "adaptive"}
ALLOWED_RESOLUTIONS = {"480p", "720p"}
ALLOWED_TYPES = {"text", "image_url", "video_url", "audio_url"}
ALLOWED_IMAGE_ROLES = {"first_frame", "last_frame", "reference_image"}
ALLOWED_VIDEO_ROLES = {"reference_video"}
ALLOWED_AUDIO_ROLES = {"reference_audio"}
ALLOWED_STATUSES = {"queued", "running", "cancelled", "succeeded", "failed", "expired"}


def _ensure(condition: bool, message: str) -> None:
    if not condition:
        raise SeedanceValidationError(message)


def validate_request(request: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    _ensure(isinstance(request, dict), "request 必须是对象")

    content = request.get("content")
    _ensure(isinstance(content, list) and content, "request.content 必须是非空数组")

    if "ratio" in request:
        _ensure(request["ratio"] in ALLOWED_RATIOS, f"ratio 仅支持: {sorted(ALLOWED_RATIOS)}")

    if "resolution" in request:
        _ensure(request["resolution"] in ALLOWED_RESOLUTIONS, "resolution 仅支持 480p / 720p")

    if "duration" in request and request["duration"] is not None:
        duration = request["duration"]
        _ensure(isinstance(duration, int), "duration 必须是整数")
        _ensure(duration == -1 or 4 <= duration <= 15, "duration 仅支持 -1 或 4~15")

    if "frames" in request and request["frames"] is not None:
        _ensure(isinstance(request["frames"], int) and request["frames"] > 0, "frames 必须是正整数")
        if "duration" in request and request["duration"] is not None:
            warnings.append("同时传了 frames 和 duration，服务端会优先使用 frames")

    if "execution_expires_after" in request and request["execution_expires_after"] is not None:
        ttl = request["execution_expires_after"]
        _ensure(isinstance(ttl, int), "execution_expires_after 必须是整数")
        _ensure(3600 <= ttl <= 259200, "execution_expires_after 范围应为 3600~259200 秒")

    if "service_tier" in request and request["service_tier"] not in (None, "default"):
        warnings.append("当前文档仅明确了 service_tier=default")

    counts = {
        "text": 0,
        "first_frame": 0,
        "last_frame": 0,
        "reference_image": 0,
        "reference_video": 0,
        "reference_audio": 0,
    }

    for idx, item in enumerate(content, start=1):
        _ensure(isinstance(item, dict), f"content[{idx}] 必须是对象")
        item_type = item.get("type")
        _ensure(item_type in ALLOWED_TYPES, f"content[{idx}].type 不支持: {item_type}")

        if item_type == "text":
            _ensure(bool(str(item.get("text", "")).strip()), f"content[{idx}].text 不能为空")
            counts["text"] += 1
            continue

        role = item.get("role")
        media_block = item.get(item_type)
        _ensure(isinstance(media_block, dict), f"content[{idx}].{item_type} 必须是对象")
        _ensure(bool(str(media_block.get("url", "")).strip()), f"content[{idx}].{item_type}.url 不能为空")

        if item_type == "image_url":
            _ensure(role in ALLOWED_IMAGE_ROLES, f"content[{idx}].role 仅支持 {sorted(ALLOWED_IMAGE_ROLES)}")
            counts[role] += 1
        elif item_type == "video_url":
            _ensure(role in ALLOWED_VIDEO_ROLES, f"content[{idx}].role 必须为 reference_video")
            counts["reference_video"] += 1
        elif item_type == "audio_url":
            _ensure(role in ALLOWED_AUDIO_ROLES, f"content[{idx}].role 必须为 reference_audio")
            counts["reference_audio"] += 1

    _ensure(counts["reference_image"] <= 9, "reference_image 最多 9 张")
    _ensure(counts["reference_video"] <= 3, "reference_video 最多 3 个")
    _ensure(counts["reference_audio"] <= 3, "reference_audio 最多 3 个")

    has_first_last_scene = counts["first_frame"] > 0 or counts["last_frame"] > 0
    has_multimodal_reference_scene = counts["reference_image"] > 0 or counts["reference_video"] > 0

    if counts["last_frame"] > 0:
        _ensure(counts["first_frame"] > 0, "使用 last_frame 时必须同时提供 first_frame")

    if has_first_last_scene:
        _ensure(not has_multimodal_reference_scene, "首帧/首尾帧场景不能和 reference_image/reference_video 混用")

    if counts["reference_audio"] > 0:
        _ensure(
            counts["reference_image"] > 0 or counts["reference_video"] > 0,
            "reference_audio 不能单独传入，至少需要搭配 1 个 reference_image 或 reference_video",
        )

    if counts["text"] == 0 and not has_multimodal_reference_scene and not has_first_last_scene:
        warnings.append("当前请求没有 text，也没有有效的参考素材，可能无法生成有效结果")

    return warnings
