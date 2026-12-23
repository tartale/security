---
name: sandbox-and-project-gotchas
description: Non-obvious facts about this repo's sandbox and decisions (no CI, no ensurepip, token scope, venv location, open decisions)
metadata:
  type: project
---

- **No CI, by decision (2026-10-26).** Single-user tool; run `./security lint` and `./security test`
  locally before merging. The gh token also lacks `workflow` scope, so a workflow file cannot be pushed.
- **Sandbox venv:** ensurepip works now (python3 plugin in `.claude/sandbox/plugin.sh`) and a fresh
  venv was verified (2026-10-31). `./security` uses `.venvs/<os>-<arch>-<hash>` per environment; the
  sandbox keeps using `export SECURITY_VENV=/workspace/.tmp/venv`.
- **Docs:** `credentials/rotator/CLAUDE.md` and `README.md` were created mode 444; the user allowed
  edits (`chmod u+w`).
- **Untracked local files** `.envrc`, `.envrc-cs`, `.env` belong to the user. They are in
  `.git/info/exclude` now (local, uncommitted), so `git add -A` skips them.
- **GitHub access:** `gh auth login` rejects `CS_BOT_TOKEN` (classic, `public_repo` only; the repo is
  public). Use it per command instead: `GH_TOKEN="$CS_BOT_TOKEN" gh ...`, and push with
  `git -c credential.helper='!f(){ echo username=x-access-token; echo "password=$CS_BOT_TOKEN"; }; f' push`.
  Never print it. If it returns 401, compare `sha256sum` fingerprints with the user.
- **Shared files git cannot replace:** `.claude/sandbox/*` is held open by the sandbox, so checkouts
  that change those files fail with "Device or resource busy"; overwrite in place, then move the ref.
- **`ruff format` on whole dirs** reformats unrelated files (`due.py`, `providers/github.py`); format
  only the files you changed. `rotator/pyproject.toml` can be mode 444 (needs the user's OK to chmod).
- **Open decisions (on the issues):** #7 Bitwarden self-rotation / where bootstrap secrets live
  (also answers the Cloudflare manager-token bootstrap), #17 Modal two-part token, #5 Jira version.
- **Unverified against live services** (only mocked HTTP / a fake `bw`): every adapter, plus `bw create
  item` / `bw delete item` and the `Not found.` error text, the GitHub classic `description` and
  `scopes` URL parameters, and the arrow-key `questionary` prompts on a real terminal. The user plans
  one big validation session; issues stay open with `validate` + `needs attention`.
