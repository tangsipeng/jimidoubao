from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any


def setup_project_logging(workspace_dir: str | Path) -> dict[str, logging.Logger]:
    """Configure separate web and backend log files for this project."""
    log_dir = Path(workspace_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    web_logger = _build_logger("seedance.web", log_dir / "web.log")
    backend_logger = _build_logger("seedance.backend", log_dir / "backend.log")
    return {"web": web_logger, "backend": backend_logger}


def get_web_logger() -> logging.Logger:
    return logging.getLogger("seedance.web")


def get_backend_logger() -> logging.Logger:
    return logging.getLogger("seedance.backend")


def _build_logger(name: str, path: Path) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not any(isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename) == path for handler in logger.handlers):
        handler = RotatingFileHandler(path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s"))
        logger.addHandler(handler)

    return logger


def safe_json(data: Any) -> str:
    try:
        return json.dumps(data, ensure_ascii=False, default=str)
    except Exception:
        return str(data)
