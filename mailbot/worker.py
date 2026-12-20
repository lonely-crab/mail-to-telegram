import imaplib
import json
import logging
import re

from mailbot.classify import classify
from mailbot.mail import format_message, parse_message

log = logging.getLogger(__name__)


def imap_response(client, key):
    _, values = client.response(key)
    if not values or not values[0]:
        raise RuntimeError(f"IMAP server did not provide {key}")
    return values[0].decode("ascii")


def check_ok(status):
    if status != "OK":
        raise RuntimeError("IMAP operation failed")


def fetch_data(client, uid, query):
    status, data = client.uid("fetch", str(uid), query)
    check_ok(status)
    return data


def read_size(data):
    for item in data:
        if isinstance(item, bytes):
            match = re.search(rb"RFC822\.SIZE\s+(\d+)", item, re.I)
            if match:
                return int(match.group(1))
    raise RuntimeError("IMAP server did not return message size")


def read_body(data):
    for item in data:
        if isinstance(item, tuple) and isinstance(item[1], bytes):
            return item[1]
    raise RuntimeError("IMAP server did not return message body")


def message_vanished(client, uid):
    status, result = client.uid("search", None, "UID", f"{uid}:{uid}")
    check_ok(status)
    if not result or result[0] is None:
        raise RuntimeError("IMAP server did not return search results")
    return uid not in [int(value) for value in result[0].split()]


def scan_account(account, config, store):
    account_id = account["id"]
    state = store.account(account_id)
    if not state["enabled"]:
        return
    client = imaplib.IMAP4_SSL(account["host"], account["port"], timeout=30)
    try:
        check_ok(client.login(account["username"], account["password"])[0])
        check_ok(client.select(account["folder"], readonly=True)[0])
        validity = imap_response(client, "UIDVALIDITY")
        if state["uidvalidity"] is None:
            uidnext = int(imap_response(client, "UIDNEXT"))
            store.initialize(account_id, validity, uidnext - 1)
            store.status(account_id, "подключён; начальная позиция сохранена")
            return
        if state["uidvalidity"] != validity:
            raise RuntimeError("UIDVALIDITY changed")
        status, result = client.uid("search", None, "UID", f"{state['last_uid'] + 1}:*")
        check_ok(status)
        uids = sorted(int(value) for value in (result[0] or b"").split() if int(value) > state["last_uid"])
        for uid in uids[: config["service"]["batch_size"]]:
            if not store.account(account_id)["enabled"]:
                break
            try:
                size = read_size(fetch_data(client, uid, "(RFC822.SIZE)"))
                headers_only = size > config["service"]["max_message_mb"] * 1024 * 1024
                query = "(BODY.PEEK[HEADER])" if headers_only else "(BODY.PEEK[])"
                raw = read_body(fetch_data(client, uid, query))
            except RuntimeError:
                # A message can be moved/deleted between SEARCH and FETCH.
                if not message_vanished(client, uid):
                    raise
                if not store.save_message(account_id, uid, None):
                    break
                continue
            mail = parse_message(raw, headers_only=headers_only)
            decision = classify(
                mail, store.rules(), config.get("ai", {}), store.setting("builtin_rules", "on") == "on"
            )
            parts = format_message(account["address"], mail) if decision == "important" else None
            if not store.save_message(account_id, uid, parts):
                break
        store.status(account_id, "подключён; проверка выполнена")
    finally:
        try:
            client.logout()
        except (OSError, imaplib.IMAP4.error):
            pass


def drain_outbox(telegram, owner_id, store):
    while True:
        row = store.next_outbox()
        if not row:
            return
        parts = json.loads(row["parts"])
        telegram.send(owner_id, parts[row["next_part"]])
        store.advance_outbox(row)


def mail_loop(config, store, telegram, stop):
    while not stop.is_set():
        for account in config["accounts"]:
            if stop.is_set():
                break
            try:
                scan_account(account, config, store)
            except Exception as exc:
                # Never log exception text: provider responses can contain private data.
                label = (
                    "изменился UIDVALIDITY; требуется ручная проверка"
                    if str(exc) == "UIDVALIDITY changed"
                    else "ошибка подключения или обработки; повторим позже"
                )
                store.status(account["id"], label)
                log.warning("Mailbox processing failed (%s)", type(exc).__name__)
            try:
                drain_outbox(telegram, config["telegram"]["owner_id"], store)
            except Exception as exc:
                log.warning("Telegram delivery failed (%s); queued for retry", type(exc).__name__)
        stop.wait(config["service"]["poll_seconds"])


def bot_loop(bot, store, stop):
    while not stop.is_set():
        try:
            offset = int(store.setting("telegram_offset", "0"))
            updates = bot.telegram.call(
                "getUpdates", offset=offset, timeout=20, allowed_updates=["message", "callback_query"]
            )
            for update in updates:
                bot.handle(update)
                store.set_setting("telegram_offset", update["update_id"] + 1)
        except Exception as exc:
            log.warning("Telegram polling failed (%s); retrying", type(exc).__name__)
            stop.wait(5)
