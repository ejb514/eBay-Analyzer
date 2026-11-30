"""Runtime settings, read from environment variables (and an optional .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    ebay_client_id: str = os.getenv("EBAY_CLIENT_ID", "")
    ebay_client_secret: str = os.getenv("EBAY_CLIENT_SECRET", "")
    ebay_env: str = os.getenv("EBAY_ENV", "production")
    ebay_marketplace: str = os.getenv("EBAY_MARKETPLACE", "EBAY_US")
    sold_provider: str = os.getenv("SOLD_PROVIDER", "mock")
    active_provider: str = os.getenv("ACTIVE_PROVIDER", "mock")
    watch_interval_minutes: float = float(os.getenv("WATCH_INTERVAL_MINUTES", "15"))
    comp_lookback_days: int = int(os.getenv("COMP_LOOKBACK_DAYS", "365"))
    db_path: str = os.getenv("DB_PATH", str(ROOT / "data" / "cards.db"))
    sold_csv_dir: str = os.getenv("SOLD_CSV_DIR", str(ROOT / "data" / "sold_csv"))

    @property
    def ebay_api_base(self) -> str:
        return "https://api.sandbox.ebay.com" if self.ebay_env == "sandbox" else "https://api.ebay.com"

    @property
    def has_ebay_keys(self) -> bool:
        return bool(self.ebay_client_id and self.ebay_client_secret)


settings = Settings()
