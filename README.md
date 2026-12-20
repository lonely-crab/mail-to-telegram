# Mail to Telegram

A small self-hosted bridge for multiple Gmail and Mail.ru inboxes. It checks email over IMAP, filters messages using editable rules and optionally a local Ollama model, and sends selected mail to a private Telegram bot chat. The service itself uses only the Python standard library.

- **[Инструкция на русском](README.ru.md)**
- **[English user guide](README.en.md)**
- **[Agent handoff and architecture](AGENTS.md)**

The software is provided as a starting point, not a guarantee that every important email will be identified. Test it with your own mail before relying on it for time-critical messages.
