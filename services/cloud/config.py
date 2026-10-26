from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class CloudConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    free_plan_confirmed: bool = False
    cloudflare_account_id: str = ""
    state_dir: Path = Path("/var/lib/april-cloud")
    public_origin: str = ""
    core_url: str = "http://127.0.0.1:8765"
    runtime_url: str = "http://127.0.0.1:8766"
    text_neurons: int = Field(default=7500, ge=1, le=7500)
    voice_neurons: int = Field(default=1500, ge=1, le=1500)
    timezone: Literal["Europe/London"] = "Europe/London"
    max_task_seconds: int = Field(default=900, ge=30, le=900)

    @model_validator(mode="after")
    def validate_endpoints(self) -> CloudConfig:
        for url in (self.core_url, self.runtime_url):
            p = urlparse(url)
            if p.scheme != "http" or p.hostname != "127.0.0.1" or p.username or p.password:
                raise ValueError("Internal services must use HTTP on 127.0.0.1")
            if p.path not in ("", "/") or p.query or p.fragment:
                raise ValueError("Internal URLs must be origin-only")
        if self.public_origin:
            p = urlparse(self.public_origin)
            if (
                p.scheme != "https"
                or not (p.hostname or "").endswith(".ts.net")
                or p.username
                or p.password
                or p.path not in ("", "/")
                or p.query
                or p.fragment
                or p.port not in (None, 443)
            ):
                raise ValueError("public_origin must be a private Tailscale HTTPS origin")
        if not self.state_dir.is_absolute():
            raise ValueError("state_dir must be absolute and outside the source repository")
        return self

    def require_enabled(self) -> None:
        if not self.enabled or not self.free_plan_confirmed:
            raise ValueError(
                "Cloud edition requires explicit enablement and Free-plan confirmation"
            )
        if not re.fullmatch(r"[a-fA-F0-9]{32}", self.cloudflare_account_id):
            raise ValueError("Cloudflare account ID must contain 32 hexadecimal characters")
        if not self.public_origin:
            raise ValueError("Set public_origin after Tailscale HTTPS setup")

    @property
    def database(self) -> Path:
        return self.state_dir / "control.sqlite3"


def load_cloud_config() -> CloudConfig:
    path = os.environ.get("APRIL_CLOUD_CONFIG")
    if not path:
        raise ValueError("APRIL_CLOUD_CONFIG is not set; cloud features are disabled")
    cfg = CloudConfig.model_validate(yaml.safe_load(Path(path).read_text()) or {})
    cfg.require_enabled()
    return cfg
