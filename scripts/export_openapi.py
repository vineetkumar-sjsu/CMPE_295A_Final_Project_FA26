"""Export every service's OpenAPI document to contracts/openapi/ (make contracts). Owner: VK.

`--check` fails if the committed files differ from the apps (make contracts-check).
"""

import argparse
import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVICES = {
    "control-api": ("am_control.app", "create_app"),
    "broker": ("am_broker.app", "create_app"),
    "broker-internal": ("am_broker.app", "create_internal_app"),
    "runtime": ("am_runtime.app", "create_app"),
    "llm-gateway": ("am_llm_gateway.app", "create_app"),
    "demo-saas": ("am_demo_saas.app", "create_app"),
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    out_dir = ROOT / "contracts" / "openapi"
    out_dir.mkdir(parents=True, exist_ok=True)
    drift = []
    for name, (module, factory) in SERVICES.items():
        app = getattr(importlib.import_module(module), factory)()
        text = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"
        path = out_dir / f"{name}.json"
        if args.check:
            if not path.exists() or path.read_text() != text:
                drift.append(path.name)
        else:
            path.write_text(text)
    if drift:
        print("OpenAPI drift (run `make contracts`):", ", ".join(drift), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
