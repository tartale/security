# security

Personal security tooling. One root CLI, `./security`, controls every subproject.

```
./security --help
./security credentials --help   # rotate, test, lint; see credentials/rotator/
./security credentials --init   # interactive setup of the vault, providers and credentials
./security lint                         # lint every project
./security test                         # test every project
```

The first run creates this environment's venv, `.venvs/<os>-<arch>-<repo path hash>`, and installs
the projects into it. Each machine or container sharing the checkout gets its own; override the
location with `SECURITY_VENV`. New subprojects are mounted in `src/security/cli.py`.

| Path | What |
|---|---|
| `credentials/rotator/` | Rotate API keys and tokens, distribute to Bitwarden and env files |
