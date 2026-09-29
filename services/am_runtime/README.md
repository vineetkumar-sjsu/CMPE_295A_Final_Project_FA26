# am-runtime

Owner: **NG**. Runtime service: image builds and hardened agent workloads (docker / kubernetes back ends).

Spec: `docs/plan/06-runtime-llm-demosaas.md` §1 (P1: docker back end, shared `am-agents` network).

## Run

```bash
uv run python -m am_runtime   # listens on :8200
```

In the Compose stack it runs as root with the Docker socket mounted (docs/plan/00 A-33).

## Layout

| Module | Purpose |
|---|---|
| `api.py` | `/internal/v1` routes (builds, containers, capacity), internal-token guarded |
| `builds.py` | FIFO build worker: bundle → context → `docker build` → push → digest from the registry |
| `bundle.py` | safe bundle extraction (same rules as control-api's publish check) |
| `containers.py` | container create/status/logs/stop/delete with the §1.3 hardening contract, capacity, GC |
| `docker_ops.py` | the only code that talks to Docker (`DockerOps` protocol, `EngineDockerOps`) |
| `build/Dockerfile.agent.tmpl` | the fixed agent image template (06 §1.1 step 3) |

## Tests

- `uv run pytest services/am_runtime` runs everything. Unit tests use an in-memory fake Docker
  (`tests/fakes.py`).
- `tests/test_docker.py` (`@pytest.mark.docker`) runs hardening tests 1–6 of 06 §1.3 and a real
  build through the template. It creates its own internal network, a dummy `broker` HTTP server,
  a private registry on a random localhost port and a probe image, all named `amtest-<suffix>-…`,
  and removes them afterwards. It never touches the `make up` stack. The build test downloads the
  `hatchling==1.33.0` wheel and is skipped when offline.

## Implementation decisions

- **Settings** (all `AM_*`, docs/plan/02 §6): every runtime variable is read, plus
  - `AM_REGISTRY_URL` (default `http://registry:5000`): where the runtime itself reads the image
    digest (`HEAD /v2/<repo>/manifests/<version>`). The host daemon pushes to the same registry as
    `AM_REGISTRY_PUSH_PREFIX` (`localhost:5001/agents`);
  - `AM_WHEELS_DIR` (`/opt/am/wheels`), `AM_BUILD_TEMPLATE_PATH`, `AM_BUILD_TIMEOUT_S` (600),
    `AM_GC_INTERVAL_S` (60), `AM_GC_EXITED_AFTER_S` (600).
- **Validation vs runtime checks:** `ContainerCreate.env`, `image_ref` and `resources` are checked
  by the runtime, not by pydantic, so it can answer with the specific codes `ENV_NOT_ALLOWED`,
  `IMAGE_NOT_ALLOWED` and `RESOURCE_LIMIT` (02 §5.1), using the constants in
  `am_contracts.runtime`. `attempt`, `deadline_s`, `grace_s` and `tail` use `VALIDATION_ERROR`.
- **Create is idempotent** by container name (`am-run-<run_id>-<attempt>`): an existing container
  returns `200 {created: false}`. A missing image is pulled; a failed pull is `IMAGE_NOT_FOUND`.
  If `start` fails the container is removed again and the call is `500 RUNTIME_ERROR`, so a retry
  starts cleanly.
- **Deadline:** the container carries the label `io.agentmkt.deadline` (unix time =
  create time + `deadline_s`). The GC loop kills running run containers past it.
- **GC** (every 60 s): removes run containers that exited (or never started) more than 10 minutes
  ago, kills overdue ones, and removes `io.agentmkt.kind=run-net` networks without containers
  (P2 per-run networks).
- **Agent env:** containers are created with `use_config_proxy=False`, so the daemon user's proxy
  settings are never injected. The env holds exactly the four `PLATFORM_*` keys (plus the image's
  own variables such as `PATH`).
- **`stop`** returns `202 {}` immediately and runs `docker stop -t grace_s` in the background;
  `delete` force-removes and treats a missing container as success (`204`).
- **Logs:** `tail` lines of stdout+stderr, each truncated to 4000 characters.
- **Builds:**
  - `build_id = uuid5(namespace, version_id)`, so `POST /builds` is idempotent by `version_id`
    and a restarted runtime finds the same id on disk.
  - The bundle path must resolve inside `AM_DATA_DIR`; otherwise `POST` returns
    `422 BUNDLE_INVALID`. Unsafe bundles (links, `..`, size limits) and bundle-rule violations
    (`am_manifest.validate_bundle_files` → `BUILD_CONFIG_NOT_ALLOWED`) fail the build with that
    code as the error prefix.
  - Every `*.whl` in `AM_WHEELS_DIR` is copied into the context; a missing `agentmkt_sdk-*.whl`
    fails the build.
  - The context (rendered `Dockerfile`, `wheels/`, `app/`) is sent to the daemon as a tar
    (`custom_context`), so it works from inside the runtime container.
  - A pip "no matching distribution" line becomes the error
    `dependency X has no wheel; agents may only depend on packages with wheels`. Other build
    errors use the last line of Docker's error message.
  - State is written to `/data/builds/<build_id>.json` after each transition and the full log
    (capped at 1 MB) to `<build_id>.log`. `log_tail` is always the real last 200 lines, even when
    the full log was truncated. On start, builds that were `queued` or `building` are queued again
    (oldest first); finished builds are served from disk.
  - The pushed local image is kept: the host daemon can run it without pulling.
