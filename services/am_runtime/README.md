# am-runtime

Owner: **NG**. Runtime service: image builds and hardened agent workloads (docker / kubernetes back ends).

Spec: see `docs/plan/` (start with README.md).

## Run

```bash
uv run python -m am_runtime   # listens on :8200
```

## Implementation decisions

- **P1-NG-00 skeleton:** every `/internal/v1` route of 06 §1.1–1.2 is declared with its `am_contracts.runtime` models, guarded by the internal token, and returns `501 NOT_IMPLEMENTED` until P1-NG-06. **Exception, builds:** `POST /builds` is accepted (idempotent by `version_id`) and the build is immediately `failed` with error "runtime builds are not implemented yet (P1-NG-06)". A 501 would make the worker treat the build as a transient error and retry until its 15-minute timeout; a definite `failed` verdict keeps publishing testable end to end (`tests/e2e/test_control_plane.py`). Build state is in memory until P1-NG-06.
- **Contract-level validation vs runtime checks:** `ContainerCreate.env`, `image_ref` and `resources` are not range-checked by pydantic, so the runtime can answer with the specific codes `ENV_NOT_ALLOWED`, `IMAGE_NOT_ALLOWED` and `RESOURCE_LIMIT` (02 §5.1). The limits are constants in `am_contracts.runtime` (`ALLOWED_ENV_KEYS`, `CPU_MIN`…`PIDS_MAX`, `IMAGE_REF_SUFFIX_PATTERN`). `attempt`, `deadline_s`, `grace_s` and `tail` use ordinary `VALIDATION_ERROR`.
- `POST /containers/{ref}/stop` returns `202 {}`; `DELETE /containers/{ref}` returns `204` with no body.
