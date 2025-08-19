import os
from dataclasses import dataclass
from typing import List, Optional

from dotenv import load_dotenv


load_dotenv()


def _parse_admin_ids(raw: Optional[str]) -> List[int]:
    if not raw:
        return []
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    result: List[int] = []
    for p in parts:
        try:
            result.append(int(p))
        except ValueError:
            continue
    return result


@dataclass
class Config:
    bot_token: str
    admin_ids: List[int]
    admin_alert_chat_id: Optional[int]
    database_path: str


def load_config() -> Config:
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    admin_ids = _parse_admin_ids(os.getenv("ADMIN_IDS"))
    admin_alert_chat_id_env = os.getenv("ADMIN_ALERT_CHAT_ID")
    admin_alert_chat_id = int(admin_alert_chat_id_env) if admin_alert_chat_id_env else None
    database_path = os.getenv("DATABASE_PATH", "/workspace/olimp_bot/data/feedback.db").strip()
    return Config(
        bot_token=bot_token,
        admin_ids=admin_ids,
        admin_alert_chat_id=admin_alert_chat_id,
        database_path=database_path,
    )