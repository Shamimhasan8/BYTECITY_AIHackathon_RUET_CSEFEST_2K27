"""Application settings (env-driven, with spec defaults)."""
from __future__ import annotations

import os


class Settings:
    """Runtime settings. Defaults follow the official problem statement."""

    def __init__(self) -> None:
        self.host: str = os.environ.get("NW_HOST", "0.0.0.0")
        self.port: int = int(os.environ.get("PORT", os.environ.get("NW_PORT", "8000")))
        # Single process, single worker: in-memory state must not fork.
        self.log_level: str = os.environ.get("NW_LOG_LEVEL", "info")


settings = Settings()
