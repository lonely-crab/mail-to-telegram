# Agent handoff

## Purpose and constraints

This is a private, single-owner Gmail/Mail.ru IMAP-to-Telegram bridge intended for Ubuntu 24.04, Docker, 1 vCPU and 1 GB RAM. The owner wants multiple mailboxes, configurable importance rules, per-mailbox pause and catch-up, sender/recipient metadata and attachment names. Never ask the user to paste credentials or message contents into the chat. Preserve privacy and minimize resource usage. Human documentation is bilingual (`README.ru.md`, `README.en.md`); update both when behavior changes.

## Architecture

- `mailbot/__main__.py`: loads TOML, initializes SQLite and starts the Telegram polling thread and mailbox loop.
- `config.py`: checks basic settings, mailbox IDs and the local Ollama URL allowlist. Gmail OAuth is not implemented; use an app password where Google permits it.
- `worker.py`: IMAP-over-TLS readonly SELECT and UID polling with `BODY.PEEK`, scans a bounded batch per mailbox. First successful connection sets the cursor to UIDNEXT-1, deliberately excluding historical messages. UIDVALIDITY changes stop the mailbox. Model and network failures must not cause cursor advances past an unprocessed message.
- `store.py`: SQLite transactions store stable per-account identity and cursor, enabled flag, custom rules, an outbox, Telegram offset and idempotent state-changing update IDs. Message selection and cursor advancement are atomic. Outbox parts are advanced after Telegram success, with at-least-once semantics (a crash can duplicate).
- `mail.py`: MIME parsing, plain HTML conversion, metadata and bounded Telegram chunks. Oversized raw messages are fetched headers-only and sent with a warning. Attachments are listed but not sent.
- `classify.py`: custom important > custom ignore > optional built-in important patterns > optional List-Unsubscribe ignore > optional Ollama > important fallback. `/defaults` switches both built-in rules. Oversized messages are always important. Rules are case-insensitive substrings. Ollama requests bypass proxies, reject redirects, and connect directly to a resolved private IP for an allowlisted hostname. Email is untrusted: local model has no tools or access to settings. Classifiers can produce false negatives.
- `telegram.py`: Bot API via stdlib HTTPS; each command/callback checks both `from.id` and private `chat.id` against owner ID. Unauthorized updates get no response. State-changing Telegram updates are idempotent.
- `compose.yaml`: unprivileged read-only bot container; optional Ollama service under `ai` profile. No AI port is published. The GitHub deployment workflow starts only `mailbot`; Ollama and models are never started or pulled automatically. The model is experimental and likely exceeds the 1 GB RAM budget; keep `ai.enabled=false` on the current host unless it is upgraded and benchmarked.

## Development

Python 3.11+; runtime uses standard library only. Run tests with `python3 -m unittest discover -s tests -v`; lint with pinned Ruff `ruff==0.11.13` using `ruff check .` and `ruff format --check .`; validate and build with `docker compose config --quiet` and `docker build -t mail-to-telegram:local .`. GitHub Actions runs these checks on push and pull requests, and deploys only successful pushes to `main` using the `production` environment. Deployment secrets include SSH connection and known-host data plus the complete TOML as `MAILBOT_CONFIG`; never add them to files or logs. Source is rsynced while excluding `config.toml` and `data/`, then only the bot container is recreated on the server. SSH user must use a separate rootless Docker daemon, never the rootful `docker` group; the workflow sets `PATH`, `DOCKER_HOST=unix:///run/user/<uid>/docker.sock`, and container UID/GID 0 for volume access. Existing Amnezia/rootful containers must remain untouched. Ollama is optional and never started/downloaded automatically; current 1 GB host should keep `ai.enabled=false`. No credentials or network accounts are needed for tests. A real Gmail/Mail.ru/Telegram integration and 1 GB deployment require user-provided accounts/server and must be explicitly reported as unverified until run.

## Operational invariants and caveats

- `config.toml`, `data/` and copied databases contain secrets or private email; never read or log them in an agent session and never commit them. `.dockerignore` excludes them from build context.
- Stable mailbox IDs bind to host/port/username/folder. Do not silently reuse IDs for another mailbox, reset UIDVALIDITY or drop an outbox. Mail deleted or moved out of the selected folder while paused cannot be retrieved.
- Enabled status is rechecked before enqueueing and disabled outbox entries are held. An in-flight send cannot be revoked.
- Built-in rules are heuristic, not a reliability guarantee: `List-Unsubscribe` can occur on transactional email. Sender headers can be forged. There is no rejected-mail history or automated feedback mechanism. Models can follow email prompt injection despite the instruction; never add actions/tools to their context.
- Persistence includes email content in the outbox and plaintext credentials in TOML; file permissions matter. Bot messages are transmitted to Telegram, not end-to-end encrypted secret chats.
- IMAP processing fetches complete MIME up to `max_message_mb`, so decoded objects require more RAM. Larger emails only produce header notifications. No attachment upload or reliable per-message webmail link exists.
- Telegram long polling supports one active instance per bot token. Delivery and command acknowledgements can be repeated across crash windows; never claim exactly-once delivery.
- Review the actual code and tests before modifications; do not infer unimplemented features from previous conversation.
