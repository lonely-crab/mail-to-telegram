import json
import urllib.request

from mailbot.mail import split_text


class Telegram:
    def __init__(self, token):
        self.url = f"https://api.telegram.org/bot{token}/"

    def call(self, method, **data):
        request = urllib.request.Request(
            self.url + method, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=35) as response:
            payload = json.load(response)
        if not payload.get("ok"):
            raise RuntimeError("Telegram API request failed")
        return payload.get("result")

    def send(self, owner_id, text, **extra):
        return self.call("sendMessage", chat_id=owner_id, text=text, **extra)


class Bot:
    def __init__(self, telegram, owner_id, store, accounts):
        self.telegram, self.owner_id, self.store = telegram, owner_id, store
        self.accounts = {a["id"]: a for a in accounts}

    def reply(self, text, **extra):
        for part in split_text(text):
            self.telegram.send(self.owner_id, part, **extra)

    def accounts_message(self):
        keyboard = []
        for account_id, account in self.accounts.items():
            row = self.store.account(account_id)
            symbol = "✅" if row["enabled"] else "⏸"
            keyboard.append(
                [{"text": f"{symbol} {account['address']}", "callback_data": "toggle:" + account_id}]
            )
        self.reply(
            "Нажмите на ящик, чтобы включить или выключить его. "
            "При включении пропущенные письма будут обработаны.",
            reply_markup={"inline_keyboard": keyboard},
        )

    def handle(self, update):
        callback = update.get("callback_query")
        message = callback.get("message", {}) if callback else update.get("message", {})
        user = callback.get("from", {}) if callback else message.get("from", {})
        chat = message.get("chat", {})
        if (
            user.get("id") != self.owner_id
            or chat.get("id") != self.owner_id
            or chat.get("type") != "private"
        ):
            return
        if callback:
            data = callback.get("data", "")
            if data.startswith("toggle:") and data[7:] in self.accounts:
                self.store.toggle(data[7:], update["update_id"])
                try:
                    self.telegram.call(
                        "answerCallbackQuery", callback_query_id=callback["id"], text="Настройка сохранена"
                    )
                except Exception:
                    pass  # Callback queries expire; do not block processing newer updates.
                self.accounts_message()
            return
        text = message.get("text", "").strip()
        command, _, args = text.partition(" ")
        command = command.split("@", 1)[0].lower()
        if command in ("/start", "/help"):
            self.reply(
                "Команды:\n/accounts — ящики\n/rules — правила\n"
                "/rules_edit — изменение правил\n/status — состояние"
            )
        elif command == "/accounts":
            self.accounts_message()
        elif command == "/status":
            lines = []
            for account_id, account in self.accounts.items():
                row = self.store.account(account_id)
                lines.append(
                    f"{account['address']}: {'включён' if row['enabled'] else 'выключен'}; {row['status']}"
                )
            self.reply("\n".join(lines))
        elif command == "/rules":
            lines = [f"#{r['id']}: {r['action']} {r['field']} {r['value']}" for r in self.store.rules()]
            builtins = "включены" if self.store.setting("builtin_rules", "on") == "on" else "выключены"
            self.reply(
                "Ваши правила:\n"
                + ("\n".join(lines) if lines else "Пользовательских правил нет.")
                + f"\n\nВстроенные правила ({builtins}): некоторые фразы о кодах "
                "подтверждения и заказах — важно; "
                "List-Unsubscribe без такого совпадения — рассылка. Большие письма — всегда важно.\n"
                "Приоритет: пользовательское important, затем ignore, затем встроенные правила "
                "и опциональный ИИ. "
                "Неоднозначные письма пересылаются."
            )
        elif command == "/rules_edit":
            self.reply(
                "Добавить: /rule_add important|ignore sender|subject|body текст\n"
                "Например: /rule_add important sender shop@example.com\n"
                "Удалить: /rule_delete ID\nСписок и ID: /rules\n"
                "Встроенные правила: /defaults on или /defaults off\n"
                "Совпадение по подстроке без учёта регистра; important имеет приоритет."
            )
        elif command == "/defaults":
            if args not in ("on", "off"):
                self.reply("Используйте /defaults on или /defaults off.")
            else:
                self.store.set_builtin_rules(args, update["update_id"])
                self.reply("Настройка встроенных правил сохранена. /rules")
        elif command == "/rule_add":
            pieces = args.split(None, 2)
            if (
                len(pieces) != 3
                or pieces[0] not in ("important", "ignore")
                or pieces[1] not in ("sender", "subject", "body")
                or not pieces[2].strip()
            ):
                self.reply("Неверный формат. Откройте /rules_edit.")
            else:
                self.store.add_rule(pieces[0], pieces[1], pieces[2].strip(), update["update_id"])
                self.reply("Правило добавлено. /rules")
        elif command == "/rule_delete":
            if not args.isdigit():
                self.reply("Укажите ID из /rules: /rule_delete 1")
            else:
                self.reply(
                    "Правило удалено."
                    if self.store.delete_rule(int(args), update["update_id"])
                    else "Правило не найдено."
                )
