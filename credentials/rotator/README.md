# credential-rotator (working title)

A personal tool for rotating API keys and tokens across a fixed set of providers, then
distributing the new values to a password manager and to local env files.

**Status:** scaffolded (Python + typer); adapters not yet implemented.

## Goal

One command per credential (or one for everything due) that:

1. Obtains a new credential from the provider (fully automatic where an API exists,
   *assisted* where it does not).
2. Verifies the new credential works before touching anything else.
3. Saves it to the vault (Bitwarden).
4. Updates every configured destination (`.env` / `.envrc` files).
5. Revokes the old credential (or prompts you to), and writes an audit log entry.

## Why build this

No free tool covers the whole chain for this provider set. Closest prior art:
[keyrotate](https://github.com/Prompto-Studio/keyrotate) (alpha, MIT; handles
1Password/GitHub/Supabase destinations, but auto-rotation only for Resend and PostHog),
Infisical (MIT core; rotation is plan-gated and aimed at DB/cloud credentials), and
OpenBao (free; dynamic secrets for AWS/DBs, heavy to operate). See
[docs/prior-art.md](docs/prior-art.md). Reusing keyrotate's adapter model, or
contributing adapters upstream, is an open option.

## Initial scope

**Providers:** GitHub (fine-grained and classic PATs), GitHub Enterprise, RunPod, Modal,
Cloudflare, Jira Enterprise (Data Center), Bitwarden.

**Destinations:** `.env` / `.envrc` files, Bitwarden.

## Two tiers

| Mode | Meaning | Providers (current understanding) |
|---|---|---|
| `auto` | Provider has an API to mint or roll a credential; tool does everything | Cloudflare, Jira Data Center |
| `assisted` | No create API; tool opens the console page, you paste the new secret, tool does the rest | GitHub (all), RunPod, Modal, Bitwarden |

Details and verification status per provider: [docs/providers.md](docs/providers.md).

## Key design ideas

- **Config file** lists the vault, the providers and every credential: provider, mode, where it
  is kept in the vault, where it is distributed. See [docs/design.md](docs/design.md).
- **Adapters**: provider adapters (`create`, `verify`, `revoke`, `console_url`) and
  destination adapters (`write`, `read_current`).
- **Verify before write; vault before distribute; revoke last.** The old credential
  stays valid until every destination has succeeded.
- **Pre-filled console URLs** for assisted providers, opened in your desktop browser (or printed
  when there is no desktop) so the tool never touches your sessions or passwords. A classic
  GitHub token's URL carries the existing token's scopes.
- **Secrets never appear in argv, logs, or shell history.** Masked prompt or
  environment input only.

## Roadmap

1. Inventory schema + loader.
2. Destination adapters: envfile/envrc, Bitwarden (via `bw` CLI). (done)
3. Cloudflare adapter (auto, via roll endpoint). (done)
4. Jira Data Center adapter (auto create done; revoke is an assisted step, see #6).
5. Assisted flow engine + GitHub / RunPod adapters (done; Modal: see the open issue on two-part tokens).
6. Bitwarden self-rotation (last, manual step).
7. Audit log, dry-run mode, due-date reporting (done).

## Development

Run from the repo root (the launcher sets up the venv on first use):

```
./security credentials lint
./security credentials test
./security credentials rotate --check   # validate the config file
```

## Setup

```
./security credentials --init
```

Walks you through adding providers (type, shared settings such as a Jira base URL or the env var
holding a manager token) and then credentials (provider, Bitwarden item, env files, rotation
period). Everything lives in one file, `credentials/credentials.yaml` (gitignored, mode `0600`;
override with `ROTATOR_INVENTORY`). Each run starts with empty prompts and keeps what the file
already holds, saving after every addition. It asks for identifiers and locations only, never
secret values. `inventory.example.yaml` documents the schema.

## Usage

```
./security credentials rotate ID --dry-run   # show the steps, change nothing
./security credentials rotate ID             # rotate one credential
./security credentials rotate ID --restore   # put back the values saved before ID's last rotation
./security credentials rotate --due [--within 14]   # what is due; exit 1 if any is overdue
```

`rotate` lists what it will overwrite and asks before doing so (`--yes` skips that one
question). Before the first write it saves the current values to
`credentials/backups/<id>-<timestamp>.json` (directory `0700`, files `0600`). The files hold the
old secrets in plain text and are never deleted, so they are a history of old credentials; treat
the folder like your env files. `--restore` puts back the most recent one (it does not un-revoke
the old credential at the provider). For assisted providers it opens the console in your desktop
browser, or prints the URL when there is no desktop (ssh, NAS), and reads the new secret from a
hidden prompt. Revoking the old credential is a console step you confirm; exit code 2 means the
rotation worked but you said the old credential is still active. Secrets come in only through
the hidden prompt and the environment (manager tokens such as `CLOUDFLARE_ROTATOR_TOKEN`,
`JIRA_ROTATOR_TOKEN`), never argv. If the vault is locked and `BW_SESSION` is unset, `rotate`
asks for the Bitwarden master password (hidden) and unlocks it for that run; log in once first
with `bw login --apikey`. To avoid the prompt, unlock once per shell with
`export BW_SESSION="$(bw unlock --raw)"`. A missing `bw` is reported before anything else, with
the install command (`brew` and/or `npm`, whichever is present) on its own line.

Destination paths may contain `~` and `$VAR` / `${VAR}`; they are expanded when used, and an
unset variable is an error.

Every step is appended to `audit.log` (JSON lines, next to the inventory file; override with
`ROTATOR_AUDIT_LOG`). It records credential id, provider, step and outcome, never values. `due`
computes `last rotation + rotate_every_days` from the latest `rotated` entry or the inventory's
optional `last_rotated: YYYY-MM-DD`, whichever is later.

## Open decisions

- Whether GitHub gets a browser-automation adapter later (brittle; needs a logged-in Chrome).
- Rotation cadence and grace periods per credential.
