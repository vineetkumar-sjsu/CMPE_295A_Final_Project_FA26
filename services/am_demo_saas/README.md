# am-demo-saas

Owner: **SP**. demo-saas sandbox service (workspaces, sandbox tools, read-only UI). Spec:
[docs/plan/06 §3](../../docs/plan/06-runtime-llm-demosaas.md). Domain logic (datasets, tool
semantics, patches) lives in `packages/demo_saas_core`; this service adds HTTP, persistence,
webhooks and the UI.

## Run

```bash
uv run python -m am_demo_saas   # listens on :8400
uv run pytest services/am_demo_saas
```

In the dev stack the UI is public at `http://localhost:8080/sandbox/ui/workspaces/<id>` (Caddy
strips `/sandbox`); `/admin/v1` and `/tools/v1` stay on the internal network and need
`Authorization: Bearer $AM_INTERNAL_TOKEN`.

| Setting | Default | |
|---|---|---|
| `AM_DATA_DIR` | `/data` | workspaces are stored in `<AM_DATA_DIR>/demo-saas/<workspace_id>.json` |
| `AM_INTERNAL_TOKEN` | dev token | service token for `/admin/v1` and `/tools/v1`; also the HMAC key for staging UI links |
| `AM_ENV` | `dev` | `staging` makes the UI require `?sig=` |

## Implementation decisions

- **Store** (`store.py`): one JSON file per workspace, written to a temp file and renamed after
  every mutation, loaded lazily and cached in memory. Each workspace has an `asyncio.Lock`; every
  read and mutation holds it, so concurrent tool calls on one workspace run one at a time.
- **Failed calls change nothing:** a mutation runs on a copy of the workspace and is saved only if
  it finishes, so a `ToolError` half-way through leaves the stored state untouched.
- **Workspace ids from URLs** must match `ws_` + 16 hex digits; anything else is
  `404 WORKSPACE_NOT_FOUND` (no path traversal into the data directory).
- **Errors:** `ToolError` → `TOOL_ERROR` (404 for `NOT_FOUND`, 422 otherwise) with
  `details.tool_code`. Unknown dataset or a bad patch on create/reset → `422 VALIDATION_FAILED`.
  `POST /admin/v1/workspaces` with an explicit `state` whose id already exists → `409 CONFLICT`.
  `PUT …/state` whose `workspace_id` differs from the path → 422.
- **Simulated tickets** get the next free `t-NNNN` id, status `open`, and are linked to a customer
  when the requester email matches one (case-insensitive). They are not tool calls, so they don't
  go into `event_log`.
- **Webhooks** are sent once with a short-lived client (5 s timeout); the HMAC-SHA256 is over the
  exact body bytes sent. A failure or non-2xx answer is logged, never retried.
- **UI** is server-rendered HTML with no JavaScript: tabs are `?tab=` links, and
  `<meta http-equiv="refresh" content="5">` reloads the page, so a reply posted by a tool call
  shows up within 5 s. Every value is HTML-escaped (the dataset contains hostile ticket text).
  Tickets are sorted by last update, newest first.
- **UI new-ticket form** posts urlencoded fields (parsed with the standard library, so no
  `python-multipart` dependency) and answers `303` to `../<id>`, a relative URL that works both
  directly and behind the proxy's `/sandbox` prefix.
- **Staging links:** `sig` = hex HMAC-SHA256 of the workspace id keyed with `AM_INTERNAL_TOKEN`
  (`am_demo_saas.app.ui_signature`); tab links and the form carry it along. In dev the UI is
  open.
