# Contract Change Requests

Use this file to propose changes to any contract (docs/plan, `contracts/`, `packages/am_contracts/`). Format and rules: docs/plan/02 §11. Append new entries at the bottom.

```
## CR-<n>: <title>
- Raised by: NG | VK | SP   Date: YYYY-MM-DD   Task: P1-XX-NN
- Affects: <files/endpoints/models>
- Problem: ...
- Proposal: ... (exact new fields/paths/codes)
- Status: Proposed | Accepted | Rejected   Approved by: ...
```

## CR-1: `AgentEventIn.type` must accept any string so the broker can reject per event
- Raised by: SP   Date: 2026-12-03   Phase/task: P1-SP-04
- Affects: `am_contracts/sdk_api.py` (`AgentEventIn.type`), `POST /sdk/v1/events`, `contracts/openapi/broker.json`
- Problem: `AgentEventIn.type` is `Literal["log","progress","metric","artifact"]`, so a batch holding one platform event type (e.g. `state_changed`) fails request validation as a whole with `422`. 05 §3.1 requires rejecting only that event with `EVENT_TYPE_NOT_ALLOWED` and accepting the rest; NG's conformance suite (`test_events_accept_agent_types_and_reject_platform_types`) tests exactly that.
- Proposal: `type: str = Field(min_length=1, max_length=64)`; the allowed set stays `am_contracts.events.AGENT_EVENT_TYPES`, enforced per event by the broker and control-api.
- Workaround: `# WORKAROUND(CR-1)` in `am_broker/app.py` (a local request model with `type: str`).
- Status: Proposed   Approved by: —

## CR-2: action results are any JSON value, not only objects
- Raised by: SP   Date: 2026-12-03   Phase/task: P1-SP-04
- Affects: `am_contracts/sdk_api.py` (`ActionsCompleteRequest.result`, `ActionsClaimResponse.result`), `POST /sdk/v1/actions/*`
- Problem: both are typed `dict[str, Any]`, but control-api's `ActionCompleteRequest.result` / `ActionClaimResponse.result` are `Any`, the SDK's `actions.once` returns whatever the action returned, and the conformance suite completes an action with `"result": 1`.
- Proposal: `result: Any = None` in both models.
- Workaround: `# WORKAROUND(CR-2)` in `am_broker/app.py` (local request model; the claim route returns the control-api answer as is, documented with `ActionsClaimResponse`).
- Status: Proposed   Approved by: —
