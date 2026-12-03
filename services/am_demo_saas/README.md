# am-demo-saas

Owner: **SP**. demo-saas sandbox service (workspaces, sandbox tools, read-only UI).

Spec: see `docs/plan/` (start with README.md).

## Run

```bash
uv run python -m am_demo_saas   # listens on :8400
```

## Implementation decisions

- **P1-SP-00** declares the full `/admin/v1`, `/tools/v1` and `/ui` surface from 06 §3.4, each
  route returning `501 NOT_IMPLEMENTED` until P1-SP-03 implements it against `demo_saas_core`
  (P1-SP-02).
- The `/ui` routes return `HTMLResponse` (per the spec's HTML UI) but, like every other route
  here, just raise `not_implemented()` for now; there is no real template yet.
