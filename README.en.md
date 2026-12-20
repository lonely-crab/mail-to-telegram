# Email to Telegram: user guide

The service monitors several Gmail and Mail.ru mailboxes and sends selected messages to your private chat with a bot. The Python application has no third-party runtime libraries. Rules, state and the delivery queue are stored in SQLite. A local Ollama model is optional.

## Requirements

- Ubuntu 24.04, Docker, Docker Compose, and outbound access to the IMAP servers and Telegram.
- A personal Telegram account and a bot created through [@BotFather](https://t.me/BotFather). Open a private chat with it and press **Start**.
- Your numeric **Telegram user ID**, available from an informational bot such as @userinfobot. This is not your username or the bot token. Only one owner is supported.
- IMAP access to each mailbox. The example uses `imap.gmail.com:993` and `imap.mail.ru:993`, with TLS.

**Never paste secrets into chats or commit them to Git.** For a manual installation, enter them in `config.toml` on the server. For automated deployment, store the complete `config.toml` as the GitHub Actions secret `MAILBOT_CONFIG`; CI transfers it over SSH and writes it on the server with mode `600`. On the server, the config and database are protected by filesystem permissions, not encrypted at rest; server and Docker administrators can access them. Message content, including any verification codes, is sent to Telegram. A bot chat is not an end-to-end encrypted secret chat.

### Gmail access

Enable two-step verification and create a separate [Google app password](https://support.google.com/accounts/answer/185833?hl=en) for each personal account. Enter it without spaces as `password`, not your normal account password. Google recommends OAuth, but this version supports IMAP app passwords and **does not implement OAuth**. App passwords are unavailable for some accounts, including certain managed and Advanced Protection accounts; those cannot be connected with this version.

### Mail.ru access

Create an external-app password in Mail.ru's security settings, enter it as `password`, and verify that IMAP access is enabled. Refer to the current Mail.ru help if its interface has changed or app passwords are unavailable. Do not use your primary password.

## Installation

Copy the project directory securely to the server, for example as `~/mail-to-telegram`. Do not copy someone else's `config.toml` or `data/`. Run the following **on the server** in the project directory:

```bash
cd ~/mail-to-telegram
cp config.example.toml config.toml
mkdir -p data
chmod 600 config.toml
chmod 700 data
nano config.toml
```

Edit the file:

1. Set `telegram.token` to the BotFather token and `telegram.owner_id` to your numeric user ID without quotes.
2. For each `[[accounts]]` block set a unique short `id`, `address`, `host`, `port`, `username`, app `password`, and `folder = "INBOX"`.
3. Add a block for each Gmail account and remove unused examples. IDs may contain Latin letters, digits, `_`, and `-`; keep each ID stable across restarts. TOML strings are double-quoted; escape embedded quotes and backslashes as required by TOML.
4. For the initial run keep `[ai] enabled = false`.

The container must be able to read the config and `data/` directory. For rootless Docker (recommended for a dedicated deploy user), set `DOCKER_HOST` and run the process as UID/GID `0:0` inside the container: in the rootless user namespace this maps to the rootless daemon owner on the host.

```bash
export DOCKER_HOST="unix:///run/user/$(id -u)/docker.sock"
export HOST_UID=0 HOST_GID=0
docker compose up -d --build
docker compose logs --tail 50 mailbot
```

Repeat these exports in new SSH sessions. Send `/status` to the bot. Wait for a successful check of each mailbox, then send a **new** test email. Mail already present at the first successful connection of each mailbox is not imported. A failed first connection does not establish the initial cursor. With regular rootful Docker instead of rootless, set `HOST_UID` and `HOST_GID` to the owner IDs of `config.toml` and `data/`.

Inspect state and restart after editing `config.toml`:

```bash
docker compose ps
docker compose logs --tail 100 mailbot
docker compose up -d --force-recreate mailbot
```

Stop with `docker compose stop`. A subsequent `docker compose up -d` processes new messages received during downtime as long as they remain in the monitored folder. Preserve `data/` across restarts.

## CI and automated GitHub deployment

The `.github/workflows/pipeline.yml` workflow runs on every push and pull request: tests, Ruff lint, Compose validation and Docker image build. **Deployment runs automatically only after successful checks for a push to the `main` branch.** Pull requests are never deployed. The workflow connects to the server over SSH, syncs source while excluding `.git`, `config.toml` and `data/`, writes the config from a GitHub Secret, then builds and recreates only the `mailbot` container. SQLite data and an optional Ollama volume stay on the server.

### GitHub setup

1. Create a GitHub repository, add the project and push the `main` branch. Never commit `config.toml`, `data/`, keys or passwords.
2. Create a dedicated `mailbot-deploy` server account. **Do not add it to the `docker` group**: access to rootful Docker is effectively root access and grants control over the VPN containers and host files.

   ```bash
   sudo adduser --disabled-password --gecos "" mailbot-deploy
   sudo apt-get update
   sudo apt-get install -y uidmap dbus-user-session rsync
   ```

   Verify that this account has at least 65,536 subordinate UIDs/GIDs allocated:

   ```bash
   grep '^mailbot-deploy:' /etc/subuid /etc/subgid
   ```

   If entries are missing or the range is shorter than 65,536, have an administrator allocate **free, non-overlapping** ranges with `usermod --add-subuids` and `usermod --add-subgids`. Install `dockerd-rootless-setuptool.sh` (if missing, install `docker-ce-rootless-extras` from the configured Docker APT repository). Enable the user systemd service at boot:

   ```bash
   sudo loginctl enable-linger mailbot-deploy
   sudo -iu mailbot-deploy
   dockerd-rootless-setuptool.sh install --force
   export DOCKER_HOST="unix:///run/user/$(id -u)/docker.sock"
   docker info
   docker compose version
   ```

   `--force` is needed while the system rootful Docker daemon is running; **do not stop or disable it** if it hosts Amnezia VPN. The deploy account's rootless daemon is separate and the workflow connects only to that daemon. Confirm `docker info` shows the `rootless` security option. See Docker's [official Rootless mode guide](https://docs.docker.com/engine/security/rootless/) for requirements and limitations.

   Create the app directory as root but assign ownership to the deploy user:

   ```bash
   sudo install -d -o mailbot-deploy -g mailbot-deploy -m 750 /opt/mail-to-telegram
   ```

3. Create a separate SSH key only for GitHub Actions. Prepare `authorized_keys` and add its matching **public** key; `restrict` must come before the key type:

   ```bash
   sudo install -d -o mailbot-deploy -g mailbot-deploy -m 700 /home/mailbot-deploy/.ssh
   sudoedit /home/mailbot-deploy/.ssh/authorized_keys
   # line in the file: restrict ssh-ed25519 AAAA... github-actions-mailbot
   sudo chown mailbot-deploy:mailbot-deploy /home/mailbot-deploy/.ssh/authorized_keys
   sudo chmod 600 /home/mailbot-deploy/.ssh/authorized_keys
   ```

   This disables SSH forwarding, PTY and user SSH rc while allowing rsync and remote deployment commands. Store the private key only in the GitHub `SSH_PRIVATE_KEY` secret.
4. To disable password authentication for this account only, append this block to `/etc/ssh/sshd_config`:

   ```text
   Match User mailbot-deploy
       AuthenticationMethods publickey
       PasswordAuthentication no
       KbdInteractiveAuthentication no
       AllowTcpForwarding no
       X11Forwarding no
       PermitTTY no
   ```

   Validate it with `sudo sshd -t`, then reload SSH with `sudo systemctl reload ssh`. Keep the current administrator SSH session open until login with the deploy key has been verified.

5. Create a `production` environment under **Settings → Environments**. Add the secrets below under **Settings → Environments → production → Environment secrets**. You can enable required reviewers to approve deployments manually.
6. Add the server host key to `SSH_KNOWN_HOSTS` from a trusted source and verify its fingerprint with the server administrator/provider panel. Do not use an unverified `ssh-keyscan` result as the sole trust source.
7. Create the `MAILBOT_CONFIG` secret containing the complete valid `config.toml`, including the bot token, your ID and all IMAP credentials. Paste it as a multiline secret. GitHub limits each secret to 48 KB.

Required `production` environment secrets:

| Secret | Value |
|---|---|
| `SSH_HOST` | Server IP address or DNS name |
| `SSH_PORT` | SSH port, for example `22` |
| `SSH_USER` | Linux server account |
| `SSH_PRIVATE_KEY` | Private key matching the public key in `authorized_keys` |
| `SSH_KNOWN_HOSTS` | Verified OpenSSH known_hosts line(s) for this host and port |
| `DEPLOY_PATH` | Absolute project directory, e.g. `/opt/mail-to-telegram` |
| `MAILBOT_CONFIG` | Complete application TOML including its secrets |

The GitHub Actions runner must have network SSH access to the server. Install Docker Engine/CLI, the Compose plugin, rootless extras and `rsync` on the server. Create the `production` environment and populate all secrets. The workflow creates `data/` on first deployment and puts other app files in `/opt/mail-to-telegram`; check disk space and adjust `DEPLOY_PATH` if you chose another path. It explicitly sets `DOCKER_HOST` to the user's rootless daemon and `HOST_UID=0 HOST_GID=0` for volume access in the rootless user namespace. The rootful Docker daemon and Amnezia containers are not touched. The workflow does not enable the local model itself: if it is already running under the rootless `ai` Compose profile, deployment recreates only `mailbot` and preserves Ollama and its volume.

### Run checks locally

```bash
python3 -m unittest discover -s tests -v
python3 -m pip install ruff==0.11.13
ruff check .
ruff format --check .
docker compose config --quiet
docker build -t mail-to-telegram:local .
```

Any failed test, lint, Compose validation or Docker build blocks deployment. A successful push to `main` automatically publishes the new version. View results under **GitHub → Actions → CI and deploy**; workflow logs do not print secret contents.

## Bot commands

| Command | Action |
|---|---|
| `/start`, `/help` | Show commands |
| `/accounts` | List mailboxes and toggle each with its button |
| `/status` | Show last check status |
| `/rules` | Show custom rules and processing order |
| `/rules_edit` | Show rule editing help |
| `/rule_add important sender shop@example.com` | Always send matching sender |
| `/rule_add ignore subject weekly newsletter` | Ignore matching subject |
| `/rule_delete 1` | Delete a rule by ID from `/rules` |
| `/defaults off` / `/defaults on` | Disable / enable built-in rules |

Fields are `sender` (full From header), `subject`, and `body`. Matching is case-insensitive substring matching. Any custom `important` rule wins, then any `ignore` rule. Oversized messages, for which only headers are fetched, are always sent as important.

Next, a built-in pattern recognizes some verification codes and order messages; otherwise a `List-Unsubscribe` header marks a message as a newsletter. Both built-in rules can be disabled with `/defaults off`. If no rule decides, the optional local model is consulted. On model errors or ambiguous answers the message is sent. **Filtering can make mistakes:** useful messages may contain a newsletter header, and sender headers can be spoofed. Check your mailbox and add rules; rejected-message history and feedback buttons are not implemented in this version.

When an account is disabled, new messages are not processed and queued messages are held. Enabling it resumes from the saved position for messages still in the monitored folder. A send already in flight when you disable an account may still arrive. Polling defaults to `poll_seconds`; up to `batch_size` messages per account are processed per cycle, so a large backlog takes several cycles. Deleted or moved messages cannot be recovered.

## Message format and attachments

Notifications contain mailbox address, `From`, `To`, `Cc`, message date, subject, attachment names, and text. Blind-copy recipients generally are not visible in a received message. HTML is converted to plain text; images and remote resources are not loaded. Long messages are split. Actual files are **not forwarded**; names come from MIME and may include inline images.

By default only headers are fetched for messages larger than 15 MiB: a notification is sent, but body and attachment information are unavailable. Adjust `max_message_mb` cautiously on a 1 GB server. Messages are not marked read or deleted.

## Local model (experimental)

Stability, speed, and accuracy on 1 vCPU / 1 GB RAM are not guaranteed; the model may not fit in memory. Start without it and monitor available memory, disk and latency. To try it:

```bash
export HOST_UID="$(id -u)" HOST_GID="$(id -g)"
docker compose --profile ai up -d ollama
docker compose exec ollama ollama pull qwen2.5:0.5b
```

Set `enabled = true`, `url = "http://ollama:11434"`, and `model = "qwen2.5:0.5b"` in the config; recreate the bot: `docker compose up -d --force-recreate mailbot`. To stop the model, disable AI in config, recreate the bot, and run `docker compose --profile ai stop ollama`.

Classification requests are not sent to an external AI API. The Ollama image and model are downloaded from the network; selected parts of messages are passed to the model over the local Compose network. This project does not apply firewall restrictions to Ollama's network access. Models can misclassify or follow instructions in email, so do not rely on them for critical notifications. The model has no tools to control mail, rules or the bot. If it is unavailable, the email is sent.

## Troubleshooting and data preservation

- **No bot response:** press Start, check `owner_id`, the token, `/status` and logs, and ensure no other instance uses the token. Group and other users' commands are ignored.
- **Mailbox error:** check the app password, host, connectivity and folder permissions. Logs deliberately omit provider exception details and email contents. Recreate the container after fixing configuration. `UIDVALIDITY changed` means the provider changed message identifiers: processing stops for that mailbox to avoid missing messages. Back up the database and resolve its state manually; no automatic reset is implemented.
- **Permission errors:** check `HOST_UID`, `HOST_GID`, and ownership of `config.toml` and `data/`; recreate the container after fixing them.
- **Missing message:** check the source folder, rules, `List-Unsubscribe`, status and queue delay. Filtering is not guaranteed to be accurate.
- **Backups:** stop the container and securely back up all of `data/` and `config.toml`. The database contains queued message text, rules, addresses and cursors; the config contains passwords. Deleting the database starts over and skips existing history. A live SQLite backup must account for WAL files.
- **Delivery:** the queue persists until Telegram acknowledges a message and is retried on failure. A crash between Telegram accepting a message and the local acknowledgement can produce a duplicate.
- **Remove a mailbox:** disable it in the bot, remove its config block and recreate the container. Its state and queued messages remain in the database and resume if the same ID is re-added. Always use a new ID for a different mailbox.

## Project layout

- `config.example.toml`: template; `config.toml`: your secrets and settings.
- `data/mailbot.sqlite3*`: state, rules and queue, including pending message text.
- `mailbot/`: configuration, IMAP, filtering, Telegram and SQLite code.
- `compose.yaml`, `Dockerfile`: container deployment.
- `tests/`: automatic tests: `python3 -m unittest discover -s tests` (Python 3.11+).
- `AGENTS.md`: architecture and limitations for the next AI agent.
