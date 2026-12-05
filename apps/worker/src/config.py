"""Configuration and settings for PurrView worker."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings

# Walk up from src/config.py to find project root .env
_PROJECT_ROOT = Path(__file__).resolve().parents[3]  # worker/src -> worker -> apps -> project_root
_ENV_FILE = _PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = {"env_file": str(_ENV_FILE), "env_file_encoding": "utf-8", "extra": "ignore"}

    # Supabase
    supabase_url: str = Field(..., description="Supabase project URL")
    supabase_key: str = Field(..., description="Supabase service role key")

    # Gemini
    gemini_api_key: str = Field(..., description="Google Gemini API key")
    gemini_model: str = Field("gemini-2.5-flash", description="Gemini model to use")

    # RTMP Stream
    rtmp_url: str = Field(..., description="RTMP stream URL")

    # Optional Qiniu QVS dynamic URL refresh (prevents breakages on edge IP rotation)
    qiniu_access_key: str = Field("", description="Qiniu AccessKey for QVS API")
    qiniu_secret_key: str = Field("", description="Qiniu SecretKey for QVS API")
    qiniu_qvs_namespace: str = Field("", description="Qiniu QVS namespace ID")
    qiniu_qvs_stream: str = Field("", description="Qiniu QVS stream ID")
    qiniu_qvs_play_ip: str = Field("127.0.0.1", description="Client IP hint for QVS play URLs")
    qiniu_qvs_refresh_cooldown: int = Field(60, description="Min seconds between QVS URL refreshes")

    # Worker tuning
    frame_interval: int = Field(2, description="Seconds between frame extraction")
    motion_threshold: int = Field(500, description="Min non-zero pixels to trigger detection")
    motion_cooldown: int = Field(30, description="Seconds between Gemini API calls")
    idle_timeout: int = Field(60, description="Seconds of no activity to end feeding session")
    refs_dir: str = Field("data/refs", description="Directory with reference photos and refs.json")

    # Lark (Feishu) notifications
    lark_webhook_url: str = Field("", description="Lark webhook URL (empty = disabled)")

    @property
    def qvs_enabled(self) -> bool:
        """Whether Qiniu QVS dynamic URL refresh is configured."""
        return bool(
            self.qiniu_access_key
            and self.qiniu_secret_key
            and self.qiniu_qvs_namespace
            and self.qiniu_qvs_stream
        )


class ROI:
    """Region of Interest for a food bowl."""

    def __init__(self, x1: int, y1: int, x2: int, y2: int):
        self.x1 = x1
        self.y1 = y1
        self.x2 = x2
        self.y2 = y2

    def crop(self, frame):
        """Crop a frame to this ROI region."""
        return frame[self.y1 : self.y2, self.x1 : self.x2]


_settings: Settings | None = None


def get_settings() -> Settings:
    """Lazy-load settings to avoid import-time validation errors in tests."""
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
