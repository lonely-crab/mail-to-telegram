import re
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser


class PlainHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.hidden += 1
        if tag in ("p", "div", "br", "tr", "li"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head") and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def text_of(part):
    try:
        return part.get_content()
    except (LookupError, UnicodeError, ValueError):
        return (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")


def parse_message(raw, headers_only=False):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    plain, html, attachments = [], [], []
    if not headers_only:
        for part in message.walk():
            if part.is_multipart():
                continue
            filename = part.get_filename()
            disposition = part.get_content_disposition()
            if disposition == "attachment" or filename:
                attachments.append(filename or "(без имени)")
            elif part.get_content_type() == "text/plain":
                plain.append(str(text_of(part)))
            elif part.get_content_type() == "text/html":
                html.append(str(text_of(part)))
    if plain:
        body = "\n".join(plain)
    elif html:
        parser = PlainHTML()
        parser.feed("\n".join(html))
        body = "".join(parser.parts)
    else:
        body = ""
    body = re.sub(r"\n[ \t]*\n[ \t]*\n+", "\n\n", body).strip()
    return {
        "sender": str(message.get("From", "")),
        "to": str(message.get("To", "")),
        "cc": str(message.get("Cc", "")),
        "subject": str(message.get("Subject", "")),
        "date": str(message.get("Date", "")),
        "body": body,
        "attachments": attachments,
        "list_unsubscribe": bool(message.get("List-Unsubscribe")),
        "headers_only": headers_only,
    }


def split_text(text, limit=2000):
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit + 1)
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        parts.append(text)
    return parts


def format_message(address, mail):
    headers = [
        f"📬 Письмо на: {address}",
        f"От: {mail['sender'] or 'не указан'}",
        f"Кому: {mail['to'] or 'не указан'}",
    ]
    if mail["cc"]:
        headers.append(f"Копия: {mail['cc']}")
    headers.extend(
        [f"Дата письма: {mail['date'] or 'не указана'}", f"Тема: {mail['subject'] or '(без темы)'}"]
    )
    if mail["headers_only"]:
        headers.append(
            "⚠️ Письмо превышает ограничение размера. Текст и состав вложений не загружены; "
            "откройте письмо в почте."
        )
    elif mail["attachments"]:
        headers.append(f"Вложения ({len(mail['attachments'])}): " + ", ".join(mail["attachments"]))
    else:
        headers.append("Вложения: нет")
    text = "\n".join(headers)
    if mail["body"]:
        text += "\n\n" + mail["body"]
    return split_text(text)
