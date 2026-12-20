import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1,
                    uidvalidity TEXT, last_uid INTEGER, status TEXT NOT NULL DEFAULT 'not checked',
                    identity TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
                    field TEXT NOT NULL, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL,
                    parts TEXT NOT NULL, next_part INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS actions (update_id INTEGER PRIMARY KEY, result TEXT NOT NULL);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def init_accounts(self, accounts):
        with self.connect() as db:
            for account in accounts:
                identity = json.dumps(
                    [account["host"], account["port"], account["username"], account["folder"]]
                )
                existing = db.execute("SELECT identity FROM accounts WHERE id=?", (account["id"],)).fetchone()
                if existing and existing["identity"] != identity:
                    raise ValueError("Mailbox identity changed for an existing account ID; use a new ID")
                db.execute(
                    "INSERT OR IGNORE INTO accounts(id,identity) VALUES (?,?)", (account["id"], identity)
                )

    def account(self, account_id):
        with self.connect() as db:
            return db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()

    def toggle(self, account_id, update_id):
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM actions WHERE update_id=?", (update_id,)).fetchone():
                db.execute("UPDATE accounts SET enabled=1-enabled WHERE id=?", (account_id,))
                db.execute("INSERT INTO actions VALUES (?,?)", (update_id, "ok"))

    def status(self, account_id, status):
        with self.connect() as db:
            db.execute("UPDATE accounts SET status=? WHERE id=?", (status, account_id))

    def initialize(self, account_id, validity, last_uid):
        with self.connect() as db:
            db.execute(
                "UPDATE accounts SET uidvalidity=?, last_uid=? WHERE id=? AND uidvalidity IS NULL",
                (validity, last_uid, account_id),
            )

    def save_message(self, account_id, uid, parts):
        with self.connect() as db:
            current = db.execute("SELECT enabled,last_uid FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not current["enabled"] or uid <= current["last_uid"]:
                return False
            if parts:
                db.execute(
                    "INSERT INTO outbox(account_id,parts) VALUES (?,?)",
                    (account_id, json.dumps(parts, ensure_ascii=False)),
                )
            db.execute("UPDATE accounts SET last_uid=? WHERE id=?", (uid, account_id))
            return True

    def next_outbox(self):
        with self.connect() as db:
            return db.execute(
                "SELECT outbox.* FROM outbox JOIN accounts ON accounts.id=outbox.account_id "
                "WHERE accounts.enabled=1 ORDER BY outbox.id LIMIT 1"
            ).fetchone()

    def advance_outbox(self, row):
        with self.connect() as db:
            index = row["next_part"] + 1
            if index >= len(json.loads(row["parts"])):
                db.execute("DELETE FROM outbox WHERE id=?", (row["id"],))
            else:
                db.execute("UPDATE outbox SET next_part=? WHERE id=?", (index, row["id"]))

    def rules(self):
        with self.connect() as db:
            return db.execute("SELECT * FROM rules ORDER BY id").fetchall()

    def add_rule(self, action, field, value, update_id):
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM actions WHERE update_id=?", (update_id,)).fetchone():
                db.execute("INSERT INTO rules(action,field,value) VALUES (?,?,?)", (action, field, value))
                db.execute("INSERT INTO actions VALUES (?,?)", (update_id, "ok"))

    def delete_rule(self, rule_id, update_id):
        with self.connect() as db:
            previous = db.execute("SELECT result FROM actions WHERE update_id=?", (update_id,)).fetchone()
            if previous:
                return previous["result"] == "deleted"
            result = db.execute("DELETE FROM rules WHERE id=?", (rule_id,)).rowcount > 0
            db.execute("INSERT INTO actions VALUES (?,?)", (update_id, "deleted" if result else "missing"))
            return result

    def setting(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key, value):
        with self.connect() as db:
            db.execute(
                "INSERT INTO settings(key,value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )

    def set_builtin_rules(self, value, update_id):
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM actions WHERE update_id=?", (update_id,)).fetchone():
                db.execute(
                    "INSERT INTO settings(key,value) VALUES ('builtin_rules',?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (value,),
                )
                db.execute("INSERT INTO actions VALUES (?,?)", (update_id, "ok"))
