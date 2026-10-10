# agentmkt-cli

Owner: **NG**. The `agentmkt` command-line tool.

Spec: docs/plan/07 §2 (project and bundle) and §5 (commands).

## Commands

```bash
agentmkt init my-agent --template helpdesk   # or basic
agentmkt validate my-agent --phase 1
agentmkt test my-agent                       # scenarios with the mock LLM (test kit)
agentmkt package my-agent                    # dist/<slug>-<version>.tar.gz, size, sha256
agentmkt login --email dev@demo.local
agentmkt publish my-agent                    # validate → package → upload → wait for the build
agentmkt status my-agent
agentmkt logout
```

Global options: `--api-url URL`, `--json`. Exit codes: 0 success, 1 failure, 2 usage error.

| Module | Contents |
|---|---|
| `main.py` | the click commands |
| `bundle.py` | `collect_files(path)`, `build_bundle(path) -> bytes` (deterministic), `sha256` |
| `config.py` | credentials file, API URL resolution, tool-catalog lookup |
| `templates.py` | the `basic` and `helpdesk` project templates |

## Implementation decisions

- **Credentials** live in `$XDG_CONFIG_HOME/agentmkt/credentials.json` (default
  `~/.config/agentmkt/credentials.json`), created with mode 0600 through a temp file and rename.
  The API URL comes from `--api-url`, then the credentials file, then `http://localhost:8080`.
  `login --api-url` sets the URL that is saved.
- **Tool catalog:** the CLI uses a packaged copy at `agentmkt_cli/data/tool-catalog.yaml` when
  present, else the first `contracts/tools/tool-catalog.yaml` found above the project or above the
  installed package (a repository checkout). With none (SP's catalog is not written yet), it
  validates with `catalog=None` and warns on stderr that tool names were not checked.
  Copying the catalog into `data/` at build time is left for when the catalog exists.
- **`validate`** runs `am_manifest.validate_manifest` (with the bundle's file list, so
  `ENTRYPOINT_MISSING` is checked) and `validate_bundle_files` (build rules) and prints
  `path: code: message` per error. A missing `agent.yaml` is reported as `BUNDLE_INVALID`.
- **Bundle:** only `agent.yaml`, `pyproject.toml`, `README.md` at the top level, plus everything
  under `src/` and `scenarios/` except dotfiles, `__pycache__`, `.venv`, `.git`, `tests`, `dist`
  and `*.pyc`. Symlinks are rejected. The tar uses PAX format, entries sorted, mtime 0, uid/gid
  0, empty owner names, mode 0755 if the file is executable else 0644; gzip mtime 0 and no file
  name. `package` writes `<out>/<slug>-<version>.tar.gz` (default `PATH/dist`).
- **`publish`** validates with phase 3 (the server applies the platform's real phase), uploads
  the bundle as multipart field `bundle` with `Authorization: Bearer <token>`, then polls
  `GET /api/v1/developer/versions/{id}` every 3 s until `build_state` is `built`/`failed` and
  `cert_state` is `passed`/`failed`/`not_required` (a failed build stops at once). It gives up
  after 30 min. Transient 502/503/504 and network errors while polling are retried. Exit 1 if the
  build or certification failed or the upload was rejected (server validation errors printed as
  `path: code: message`).
- **`status`** reads `GET /api/v1/developer/agents/{slug}`.
- **`test`** imports `agentmkt_testkit.runner.run_project` lazily, so the CLI works without the
  test kit; without it `test` exits 1. `--llm-gateway-url` is passed only with `--llm live`.
- **`init`** module name = slug with `-` → `_`; display name = title case of the slug. `basic`
  asks one approval keyed by a hash of the message; `helpdesk` lists, reads, drafts with
  `response_model` inside evidence markers, asks one approval keyed by a hash of the drafts,
  and replies through `actions.once` with idempotency keys. Both use phase 1 tools only.
- `main.sleep` is a test seam for the polling delay.
- `login` reads the password from `AGENTMKT_PASSWORD` when set (non-interactive use in CI and
  the e2e tests); otherwise it prompts without echo.
