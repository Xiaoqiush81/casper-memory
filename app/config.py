from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    personality_path: Path
    provider: str
    model: str
    api_base: str
    api_key: str
    app_token: str
    reasoning_effort: str = ""
    native_audio: bool = False
    input_price: float | None = None
    cached_input_price: float | None = None
    output_price: float | None = None
    currency: str = "USD"

    @property
    def database_path(self) -> Path:
        return self.data_dir / "casper.db"


def get_settings() -> Settings:
    raw_data_dir = Path(os.getenv("CASPER_DATA_DIR", "./data"))
    data_dir = raw_data_dir if raw_data_dir.is_absolute() else ROOT / raw_data_dir
    raw_personality_path = Path(
        os.getenv("CASPER_PERSONALITY_PATH", "./config/personality.json")
    )
    personality_path = (
        raw_personality_path
        if raw_personality_path.is_absolute()
        else ROOT / raw_personality_path
    )
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=data_dir,
        personality_path=personality_path,
        provider=os.getenv("CASPER_PROVIDER", "demo").strip() or "demo",
        model=os.getenv("CASPER_MODEL", "").strip(),
        api_base=os.getenv("CASPER_API_BASE", "https://api.openai.com/v1").rstrip("/"),
        api_key=os.getenv("CASPER_API_KEY", "").strip(),
        app_token=os.getenv("CASPER_APP_TOKEN", "").strip(),
        reasoning_effort=os.getenv("CASPER_REASONING_EFFORT", "").strip(),
    )
