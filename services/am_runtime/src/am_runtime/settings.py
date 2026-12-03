from pathlib import Path

from am_common.settings import BaseServiceSettings

_SERVICE_ROOT = Path(__file__).resolve().parents[2]  # services/am_runtime (also in the image)


class Settings(BaseServiceSettings):
    """Runtime settings (docs/plan/02 §6). All read from `AM_*` environment variables."""

    service_name: str = "runtime"
    port: int = 8200
    data_dir: Path = Path("/data")

    # back end selection (P3 adds kubernetes)
    runtime_backend: str = "docker"
    docker_host: str = "unix:///var/run/docker.sock"
    oci_runtime: str = "runc"

    # agent networking
    agent_network: str = "am-agents"
    per_run_networks: bool = True  # P2 default (06 §1.3); false = shared AM_AGENT_NETWORK
    run_net_pool: str = "10.89.0.0/16"  # P2
    broker_container: str = "am-broker"

    # images and builds
    registry_prefix: str = "localhost:5001/agents"
    registry_push_prefix: str = ""  # empty = registry_prefix
    #: Where the runtime itself reads manifests (digest lookup). On the compose network the
    #: registry is `registry:5000`; the host daemon reaches the same registry as localhost:5001.
    registry_url: str = "http://registry:5000"
    agent_base_image: str = (
        "python:3.13.18-slim-trixie@sha256:"
        "168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7"
    )
    wheels_dir: Path = Path("/opt/am/wheels")
    build_template_path: Path = _SERVICE_ROOT / "build" / "Dockerfile.agent.tmpl"
    build_timeout_s: int = 600

    # garbage collection
    gc_interval_s: int = 60
    gc_exited_after_s: int = 600

    # kubernetes back end (P3)
    k8s_agent_namespace: str = "am-agents"
    k8s_runtime_class: str = "gvisor"
    buildkit_addr: str = "tcp://buildkitd.am-build.svc.cluster.local:1234"

    @property
    def push_prefix(self) -> str:
        return self.registry_push_prefix or self.registry_prefix
