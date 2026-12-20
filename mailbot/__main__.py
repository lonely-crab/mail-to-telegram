import logging
import os
import signal
import threading

from mailbot.config import load_config
from mailbot.store import Store
from mailbot.telegram import Bot, Telegram
from mailbot.worker import bot_loop, mail_loop


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = load_config(os.environ.get("CONFIG_PATH", "/config/config.toml"))
    store = Store(os.environ.get("DB_PATH", "/data/mailbot.sqlite3"))
    store.init_accounts(config["accounts"])
    telegram = Telegram(config["telegram"]["token"])
    bot = Bot(telegram, config["telegram"]["owner_id"], store, config["accounts"])
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    thread = threading.Thread(target=bot_loop, args=(bot, store, stop), daemon=True)
    thread.start()
    mail_loop(config, store, telegram, stop)


if __name__ == "__main__":
    main()
