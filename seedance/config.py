from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BASE_URL = "https://zhenze-huhehaote.cmecloud.cn/api/v3"
DEFAULT_MODEL = "doubao-seedance-2.0"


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


@dataclass(slots=True)
class SeedanceSettings:
    api_key: str
    base_url: str
    model: str
    workspace_dir: Path
    env_file: Path
    tmp_dir: Path
    uploads_dir: Path
    outputs_dir: Path
    jobs_dir: Path
    public_key_path: Path
    private_key_path: Path

    @classmethod
    def from_env(
        cls,
        env_file: str | Path = ".env",
        cwd: str | Path | None = None,
    ) -> "SeedanceSettings":
        workspace_dir = Path(cwd or os.getcwd()).resolve()
        env_path = Path(env_file)
        if not env_path.is_absolute():
            env_path = workspace_dir / env_path
        load_env_file(env_path)

        api_key = os.getenv("MAAS_API_KEY") or os.getenv("APIKEY") or ""
        base_url = os.getenv("MAAS_BASE_URL", DEFAULT_BASE_URL)
        model = os.getenv("MAAS_MODEL", DEFAULT_MODEL)
        tmp_dir = workspace_dir / "tmp"
        uploads_dir = workspace_dir / "uploads"
        outputs_dir = workspace_dir / "outputs"
        jobs_dir = workspace_dir / "jobs"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        uploads_dir.mkdir(parents=True, exist_ok=True)
        outputs_dir.mkdir(parents=True, exist_ok=True)
        jobs_dir.mkdir(parents=True, exist_ok=True)
        return cls(
            api_key=api_key,
            base_url=base_url,
            model=model,
            workspace_dir=workspace_dir,
            env_file=env_path,
            tmp_dir=tmp_dir,
            uploads_dir=uploads_dir,
            outputs_dir=outputs_dir,
            jobs_dir=jobs_dir,
            public_key_path=tmp_dir / "seedance_pub.pem",
            private_key_path=tmp_dir / "seedance_priv.pem",
        )

    def require_api_key(self) -> str:
        if not self.api_key:
            raise ValueError("Missing MAAS_API_KEY or APIKEY in environment/.env")
        return self.api_key

    def to_public_dict(self) -> dict:
        return {
            "base_url": self.base_url,
            "model": self.model,
            "env_file": str(self.env_file),
            "workspace_dir": str(self.workspace_dir),
            "uploads_dir": str(self.uploads_dir),
            "outputs_dir": str(self.outputs_dir),
            "jobs_dir": str(self.jobs_dir),
            "api_key_present": bool(self.api_key),
        }
