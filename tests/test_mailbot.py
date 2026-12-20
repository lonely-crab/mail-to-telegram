import json
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

from mailbot.classify import classify, classify_local
from mailbot.mail import format_message, parse_message, split_text
from mailbot.store import Store
from mailbot.telegram import Bot
from mailbot.worker import drain_outbox, scan_account

ACCOUNT = {
    "id": "one",
    "address": "user@example.com",
    "host": "imap.example.com",
    "port": 993,
    "username": "user@example.com",
    "password": "not-a-real-password",
    "folder": "INBOX",
}
CONFIG = {"service": {"batch_size": 30, "max_message_mb": 1}, "ai": {"enabled": False}}


def make_mail(subject="Hello", body="Hello there", unsubscribe=False):
    msg = EmailMessage()
    msg["From"] = "Sender <sender@example.org>"
    msg["To"] = "user@example.com"
    msg["Subject"] = subject
    if unsubscribe:
        msg["List-Unsubscribe"] = "<mailto:leave@example.org>"
    msg.set_content(body)
    return msg


class FakeIMAP:
    mails = {}
    validity = b"7"
    readonly = False
    fetch_queries = []
    fail_uid = None
    vanish_uid = None

    def __init__(self, *args, **kwargs):
        pass

    def login(self, *args):
        return "OK", []

    def select(self, folder, readonly=False):
        type(self).readonly = readonly
        return "OK", []

    def response(self, key):
        if key == "UIDNEXT":
            return key, [str(max(self.mails, default=0) + 1).encode()]
        return key, [self.validity]

    def uid(self, command, *args):
        if command == "search":
            uid_range = args[-1]
            if uid_range.endswith(":*"):
                uids = [uid for uid in self.mails if uid >= int(uid_range[:-2])]
            else:
                start, end = [int(value) for value in uid_range.split(":")]
                uids = [uid for uid in self.mails if start <= uid <= end]
            return "OK", [b" ".join(str(uid).encode() for uid in sorted(uids))]
        uid, query = int(args[0]), args[1]
        type(self).fetch_queries.append(query)
        if uid == self.vanish_uid:
            del self.mails[uid]
            type(self).vanish_uid = None
            return "OK", [None]
        if uid == self.fail_uid:
            return "NO", []
        raw = self.mails[uid]
        if query == "(RFC822.SIZE)":
            return "OK", [f"1 (UID {uid} RFC822.SIZE {len(raw)})".encode()]
        return "OK", [(b"header", raw)]

    def logout(self):
        return "BYE", []


class FakeTelegram:
    def __init__(self):
        self.sent = []
        self.calls = []
        self.fail = False

    def send(self, owner, text, **kwargs):
        if self.fail:
            raise OSError("temporary failure")
        self.sent.append((owner, text, kwargs))

    def call(self, method, **kwargs):
        self.calls.append((method, kwargs))


class MailBotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "db.sqlite3")
        self.store.init_accounts([ACCOUNT])
        FakeIMAP.mails = {1: make_mail("Old message").as_bytes()}
        FakeIMAP.validity = b"7"
        FakeIMAP.fetch_queries = []
        FakeIMAP.fail_uid = None
        FakeIMAP.vanish_uid = None

    def scan(self):
        with patch("mailbot.worker.imaplib.IMAP4_SSL", FakeIMAP):
            scan_account(ACCOUNT, CONFIG, self.store)

    def test_initial_boundary_pause_catch_up_and_non_destructive_fetch(self):
        self.scan()
        self.assertEqual(self.store.account("one")["last_uid"], 1)
        self.assertIsNone(self.store.next_outbox())
        self.store.toggle("one", 1)
        FakeIMAP.mails[2] = make_mail("Verification code", "Code: 123456").as_bytes()
        self.scan()
        self.assertEqual(self.store.account("one")["last_uid"], 1)
        self.store.toggle("one", 2)
        self.scan()
        self.assertTrue(FakeIMAP.readonly)
        self.assertIn("(BODY.PEEK[])", FakeIMAP.fetch_queries)
        self.assertEqual(self.store.account("one")["last_uid"], 2)
        telegram = FakeTelegram()
        drain_outbox(telegram, 42, self.store)
        self.assertIn("Code: 123456", telegram.sent[0][1])
        self.scan()
        self.assertIsNone(self.store.next_outbox())

    def test_failed_fetch_does_not_skip_it_or_later_message(self):
        self.scan()
        FakeIMAP.mails[2] = make_mail("A").as_bytes()
        FakeIMAP.mails[3] = make_mail("B").as_bytes()
        FakeIMAP.fail_uid = 2
        with self.assertRaises(RuntimeError):
            self.scan()
        self.assertEqual(self.store.account("one")["last_uid"], 1)
        FakeIMAP.fail_uid = None
        self.scan()
        self.assertEqual(self.store.account("one")["last_uid"], 3)

    def test_uidvalidity_change_stops_processing(self):
        self.scan()
        FakeIMAP.validity = b"8"
        with self.assertRaisesRegex(RuntimeError, "UIDVALIDITY changed"):
            self.scan()
        self.assertEqual(self.store.account("one")["last_uid"], 1)

    def test_message_removed_after_search_does_not_block_following_mail(self):
        self.scan()
        FakeIMAP.mails[2] = make_mail("Moved").as_bytes()
        FakeIMAP.mails[3] = make_mail("Still present").as_bytes()
        FakeIMAP.vanish_uid = 2
        self.scan()
        self.assertEqual(self.store.account("one")["last_uid"], 3)
        self.assertIn("Still present", json.loads(self.store.next_outbox()["parts"])[0])

    def test_outbox_retries_and_pause_holds_delivery(self):
        self.scan()
        FakeIMAP.mails[2] = make_mail().as_bytes()
        self.scan()
        telegram = FakeTelegram()
        telegram.fail = True
        with self.assertRaises(OSError):
            drain_outbox(telegram, 42, self.store)
        self.assertIsNotNone(self.store.next_outbox())
        self.store.toggle("one", 1)
        telegram.fail = False
        drain_outbox(telegram, 42, self.store)
        self.assertEqual(telegram.sent, [])
        self.store.toggle("one", 2)
        drain_outbox(telegram, 42, self.store)
        self.assertEqual(len(telegram.sent), 1)
        self.assertIsNone(self.store.next_outbox())

    def test_only_owner_in_private_chat_can_control_bot(self):
        telegram = FakeTelegram()
        bot = Bot(telegram, 42, self.store, [ACCOUNT])

        def message(update_id, user_id, chat_id, chat_type="private", text="/rules"):
            return {
                "update_id": update_id,
                "message": {
                    "from": {"id": user_id},
                    "chat": {"id": chat_id, "type": chat_type},
                    "text": text,
                },
            }

        bot.handle(message(1, 99, 99))
        bot.handle(message(2, 42, -100, "group"))
        self.assertFalse(telegram.sent)
        bot.handle(message(3, 42, 42, text="/rule_add ignore sender spam@example.com"))
        bot.handle(message(3, 42, 42, text="/rule_add ignore sender spam@example.com"))
        self.assertEqual(len(self.store.rules()), 1)
        callback = {
            "update_id": 4,
            "callback_query": {
                "id": "c",
                "from": {"id": 42},
                "message": {"chat": {"id": 42, "type": "private"}},
                "data": "toggle:one",
            },
        }
        bot.handle(callback)
        bot.handle(callback)
        self.assertFalse(self.store.account("one")["enabled"])
        callback["update_id"] = 5
        callback["callback_query"]["from"]["id"] = 99
        bot.handle(callback)
        self.assertFalse(self.store.account("one")["enabled"])

    def test_rules_and_conservative_fallback(self):
        mail = parse_message(make_mail("Verification code", "Code: 234567", True).as_bytes())
        self.assertEqual(classify(mail, [], {}), "important")
        advertisement = parse_message(make_mail("Offers", "Save today", True).as_bytes())
        self.assertEqual(classify(advertisement, [], {}), "ignore")
        self.assertEqual(classify(advertisement, [], {}, use_builtins=False), "important")
        self.store.add_rule("important", "sender", "SENDER@EXAMPLE.ORG", 1)
        self.assertEqual(classify(advertisement, self.store.rules(), {}), "important")
        self.store.add_rule("ignore", "subject", "offers", 2)
        self.assertEqual(classify(advertisement, self.store.rules(), {}), "important")
        unknown = parse_message(make_mail("Hello").as_bytes())
        with patch("mailbot.classify.classify_local", return_value=None):
            self.assertEqual(classify(unknown, [], {"enabled": True}), "important")
        advertisement["headers_only"] = True
        self.assertEqual(
            classify(advertisement, [{"action": "ignore", "field": "subject", "value": "offers"}], {}),
            "important",
        )

    def test_mime_attachments_and_long_message(self):
        msg = make_mail(body="Some text")
        msg["Cc"] = "copy@example.org"
        msg.add_attachment(b"hello", maintype="application", subtype="pdf", filename="receipt.pdf")
        mail = parse_message(msg.as_bytes())
        text = "\n".join(format_message("user@example.com", mail))
        self.assertIn("receipt.pdf", text)
        self.assertIn("copy@example.org", text)
        self.assertIn("Some text", text)
        self.assertTrue(all(len(p) <= 2000 for p in split_text("😀" * 6000)))

    def test_mailbox_id_cannot_be_reused_for_another_account(self):
        other = dict(ACCOUNT, username="other@example.com")
        with self.assertRaises(ValueError):
            self.store.init_accounts([other])

    def test_ai_refuses_public_address_and_http_redirect(self):
        mail = parse_message(make_mail().as_bytes())
        config = {"url": "http://ollama:11434"}
        public = [(2, 1, 6, "", ("8.8.8.8", 11434))]
        with (
            patch("mailbot.classify.socket.getaddrinfo", return_value=public),
            patch("mailbot.classify.http.client.HTTPConnection") as connection,
        ):
            self.assertIsNone(classify_local(mail, config))
            connection.assert_not_called()
        local = [(2, 1, 6, "", ("172.18.0.2", 11434))]
        with (
            patch("mailbot.classify.socket.getaddrinfo", return_value=local),
            patch("mailbot.classify.http.client.HTTPConnection") as connection,
        ):
            connection.return_value.getresponse.return_value.status = 302
            self.assertIsNone(classify_local(mail, config))
            connection.assert_called_once_with("172.18.0.2", 11434, timeout=40)


if __name__ == "__main__":
    unittest.main()
