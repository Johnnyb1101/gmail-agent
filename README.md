# gmail-agent

An AI-powered Gmail assistant that reads recent email, summarizes and categorizes
it with Claude, labels it, and moves bulk/junk mail to Trash — safely and
reversibly. Runs on a weekly schedule to keep an inbox tidy.

## What it does

- 📥 Reads recent emails via the Gmail API
- 🛡️ Redacts sensitive data (cards, SSNs, emails, phones, long numbers) **before** any text is sent to Claude
- 🧠 Summarizes and categorizes each email with **Claude Haiku**
- 🏷️ Applies `Agent/<Category>` labels in Gmail
- 🗑️ Moves bulk mail to **Trash** (recoverable ~30 days) — **never permanently deletes**
- ⏰ Runs weekly via Windows Task Scheduler

## Safety by design

- Uses the Gmail `modify` scope, which **cannot permanently delete** — only trash.
- Bulk operations default to a **dry run** (`DRY_RUN = True`) that only reports.
- Sensitive email content is **redacted before leaving your machine**.
- Git ignores local credentials. Install the checks below before adding your own keys.

### Protect credentials in a development clone

Keep `credentials.json`, `token.json`, `.env`, backups and logs private. Use
`.env.example` only for placeholders. Never upload a copy of the working folder.

From the repository root, run these commands with Python 3 and a recent Git
that supports `--no-lazy-fetch`. On Windows you can use `py -3` for `python3`.

```sh
python3 -I -B -S scripts/install_hooks.py
git hook run pre-commit
```

The installer copies the scanner and two hooks into this clone's Git directory.
They stay active across branches. It stops if a custom hooks path or different
hooks would conflict. Repeat setup for each clone. When the scanner changes,
review the differences and update the installed copies before relying on them.

The pre-commit check reads the entire staged snapshot. The pre-push check
reads the history reachable from each outgoing tip, including earlier versions
and commit messages. Both check sensitive filenames and common credential
formats offline. A failed scan or more than 64 MiB of unique object data
blocks the operation. For a flagged blob, match its short ID against
`git ls-files --stage` or `git rev-list --objects --all` locally.

Hooks can miss unfamiliar or encoded secrets and can be bypassed. Also enable
[GitHub push protection](https://docs.github.com/en/code-security/concepts/secret-security/push-protection).
If a secret reaches GitHub, revoke or rotate it immediately. Removing it from
the latest version leaves earlier copies in history.

## Setup (bring your own keys)

This repo contains no secrets. To run it you supply your own:

### 1. Google Cloud + Gmail API
1. Create a project at [console.cloud.google.com](https://console.cloud.google.com).
2. Enable the **Gmail API**.
3. Configure the **OAuth consent screen** (External) and add your Gmail as a **test user**.
4. Create an **OAuth client ID** of type **Desktop app**, download the JSON, rename it to
   `credentials.json`, and place it in the project root.

### 2. Anthropic API key
1. Get a key from [console.anthropic.com](https://console.anthropic.com).
2. Copy `.env.example` to `.env` and fill in:
