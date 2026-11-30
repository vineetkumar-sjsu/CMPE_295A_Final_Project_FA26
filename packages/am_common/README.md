# am-common

Owner: **VK**. Shared service plumbing: settings, logging, errors, request ids, health, internal auth.

Spec: see `docs/plan/` (start with README.md).

## Implementation decisions

- No changes were needed in P1/P2: services build on `create_base_app`, `ApiError`, `InternalClient` and `internal_token_dependency` as committed in the scaffold.
