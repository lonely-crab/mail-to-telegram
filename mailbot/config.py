import re
import tomllib
from pathlib import Path
from urllib.parse import urlparse


def load_config(path):
    with Path(path).open("rb") as file:
        config = tomllib.load(file)
    telegram = config["telegram"]
    if not telegram.get("token") or "PUT_" in telegram["token"]:
        raise ValueError("Configure the Telegram bot token")
    if not isinstance(telegram.get("owner_id"), int) or telegram["owner_id"] <= 0:
        raise ValueError("Configure a positive numeric Telegram owner_id")
    service = config.setdefault("service", {})
    for key, default, minimum in (("poll_seconds", 60, 10), ("max_message_mb", 15, 1), ("batch_size", 30, 1)):
        value = service.setdefault(key, default)
        if not isinstance(value, int) or value < minimum:
            raise ValueError(f"Invalid service setting: {key}")
    ai = config.setdefault("ai", {})
    if ai.get("enabled"):
        parsed = urlparse(ai.get("url", "http://ollama:11434"))
        if (
            parsed.scheme != "http"
            or parsed.hostname not in ("ollama", "localhost", "127.0.0.1", "::1")
            or parsed.username
            or parsed.password
        ):
            raise ValueError("AI URL must point to the local Ollama service")
    ids = set()
    for account in config.get("accounts", []):
        account_id = account.get("id", "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", account_id) or account_id in ids:
            raise ValueError("Account IDs must be unique and contain only letters, digits, _ or -")
        ids.add(account_id)
        for field in ("address", "host", "username", "password"):
            if not account.get(field) or "PUT_" in account[field]:
                raise ValueError(f"Configure {field} for account {account_id}")
        account.setdefault("port", 993)
        account.setdefault("folder", "INBOX")
    if not ids:
        raise ValueError("Configure at least one mail account")
    return config
