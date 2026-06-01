#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

from maas_seedance import MaasSeedanceClient


DEFAULT_BASE_URL = "https://zhenze-huhehaote.cmecloud.cn/api/v3"
DEFAULT_MODEL = "doubao-seedance-2.0"
DEFAULT_PROMPT = (
    "第一人称视角果茶广告：阳光下将一杯苹果果茶举到镜头前，"
    "冰块清脆碰撞，画面清新明亮，适合社交媒体短视频。"
)


def load_env_file(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        os.environ.setdefault(key, value)


def helper_demo_payload() -> dict[str, Any]:
    return {
        "content": [
            {
                "type": "text",
                "text": (
                    "全程使用视频1的第一视角构图，全程使用音频1作为背景音乐。"
                    "第一人称视角果茶宣传广告，seedance牌「苹苹安安」苹果果茶限定款；"
                    "首帧为图片1，你的手摘下一颗带晨露的阿克苏红苹果，轻脆的苹果碰撞声；"
                    "2-4 秒：快速切镜，你的手将苹果块投入雪克杯，加入冰块与茶底，用力摇晃，"
                    "冰块碰撞声与摇晃声卡点轻快鼓点，背景音：「鲜切现摇」；"
                    "4-6 秒：第一人称成品特写，分层果茶倒入透明杯，你的手轻挤奶盖在顶部铺展，"
                    "在杯身贴上粉红包标，镜头拉近看奶盖与果茶的分层纹理；"
                    "6-8 秒：第一人称手持举杯，你将图片2中的果茶举到镜头前"
                    "（模拟递到观众面前的视角），杯身标签清晰可见，背景音「来一口鲜爽」，"
                    "尾帧定格为图片2。背景声音统一为女生音色。"
                ),
            },
            {
                "type": "image_url",
                "image_url": {
                    "url": "https://ark-project.tos-cn-beijing.volces.com/doc_image/r2v_tea_pic1.jpg"
                },
                "role": "reference_image",
            },
            {
                "type": "image_url",
                "image_url": {
                    "url": "https://ark-project.tos-cn-beijing.volces.com/doc_image/r2v_tea_pic2.jpg"
                },
                "role": "reference_image",
            },
            {
                "type": "video_url",
                "video_url": {
                    "url": "https://ark-project.tos-cn-beijing.volces.com/doc_video/r2v_tea_video1.mp4"
                },
                "role": "reference_video",
            },
            {
                "type": "audio_url",
                "audio_url": {
                    "url": "https://ark-project.tos-cn-beijing.volces.com/doc_audio/r2v_tea_audio1.mp3"
                },
                "role": "reference_audio",
            },
        ],
        "generate_audio": True,
        "ratio": "16:9",
        "duration": 11,
        "watermark": False,
    }


def minimal_payload(prompt: str, duration: int, ratio: str, generate_audio: bool, watermark: bool) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": prompt}],
        "generate_audio": generate_audio,
        "ratio": ratio,
        "duration": duration,
        "watermark": watermark,
    }


def build_client(args: argparse.Namespace, api_key: str, tmp_dir: Path) -> MaasSeedanceClient:
    client = MaasSeedanceClient(
        maas_base_url=args.base_url,
        maas_api_key=api_key,
        maas_model=args.model,
        enable_video_encrypt=not args.disable_video_encrypt,
    )
    if not args.disable_video_encrypt:
        client.set_video_file_encrypt_key(
            public_key_path=str(tmp_dir / "seedance_pub.pem"),
            private_key_path=str(tmp_dir / "seedance_priv.pem"),
        )
    return client


def poll_task(
    client: MaasSeedanceClient,
    task_id: str,
    poll_interval: int,
    max_wait_seconds: int,
) -> dict[str, Any]:
    deadline = time.time() + max_wait_seconds
    last_info: dict[str, Any] = {}
    while True:
        task_info = client.query_video_generation_task(task_id)
        last_info = task_info or {}
        print("TASK_INFO=" + json.dumps(last_info, ensure_ascii=False))
        status = last_info.get("status")
        if status in {"succeeded", "failed"}:
            return last_info
        if time.time() >= deadline:
            return last_info
        time.sleep(poll_interval)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seedance API test runner")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--base-url", default=os.getenv("MAAS_BASE_URL", DEFAULT_BASE_URL))
    parser.add_argument("--model", default=os.getenv("MAAS_MODEL", DEFAULT_MODEL))
    parser.add_argument("--tmp-dir", default="tmp")
    parser.add_argument("--task-id", default="")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--duration", type=int, default=5)
    parser.add_argument("--ratio", default="16:9")
    parser.add_argument("--poll-interval", type=int, default=10)
    parser.add_argument("--max-wait-seconds", type=int, default=180)
    parser.add_argument("--output", default="")
    parser.add_argument("--use-helper-demo", action="store_true")
    parser.add_argument("--disable-video-encrypt", action="store_true")
    parser.add_argument("--download", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--generate-audio", action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument("--watermark", action=argparse.BooleanOptionalAction, default=False)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    load_env_file(Path(args.env_file))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s - %(message)s",
    )

    api_key = os.getenv("MAAS_API_KEY") or os.getenv("APIKEY")
    if not api_key:
        print("ERROR: missing MAAS_API_KEY or APIKEY in environment/.env", file=sys.stderr)
        return 1

    tmp_dir = Path(args.tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    print(
        "CONFIG="
        + json.dumps(
            {
                "base_url": args.base_url,
                "model": args.model,
                "tmp_dir": str(tmp_dir),
                "use_helper_demo": args.use_helper_demo,
                "download": args.download,
                "video_encrypt": not args.disable_video_encrypt,
            },
            ensure_ascii=False,
        )
    )

    client = build_client(args, api_key, tmp_dir)

    task_id = args.task_id.strip()
    if not task_id:
        request_data = (
            helper_demo_payload()
            if args.use_helper_demo
            else minimal_payload(
                prompt=args.prompt,
                duration=args.duration,
                ratio=args.ratio,
                generate_audio=args.generate_audio,
                watermark=args.watermark,
            )
        )
        print("REQUEST=" + json.dumps(request_data, ensure_ascii=False))
        task_id = client.create_video_generation_task(request_data)
        if not task_id:
            print("ERROR: create_video_generation_task returned empty task_id", file=sys.stderr)
            return 2
        print(f"TASK_ID={task_id}")
    else:
        print(f"TASK_ID={task_id}")

    task_info = poll_task(
        client=client,
        task_id=task_id,
        poll_interval=args.poll_interval,
        max_wait_seconds=args.max_wait_seconds,
    )
    status = task_info.get("status")
    print(f"FINAL_STATUS={status}")

    if status == "succeeded" and args.download:
        output_path = args.output or str(tmp_dir / f"{task_id}.mp4")
        ok = client.download_video(task_id, output_path)
        print(f"DOWNLOAD_OK={str(ok).lower()}")
        print(f"OUTPUT_PATH={output_path}")
        return 0 if ok else 3

    if status == "failed":
        return 4

    print("INFO: task still not finished within max wait window")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
