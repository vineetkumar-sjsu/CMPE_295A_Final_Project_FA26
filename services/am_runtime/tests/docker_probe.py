"""Runs INSIDE test agent containers (docker-marked tests). The behaviour is chosen through
PLATFORM_RUN_TOKEN, because the runtime allows no other environment variables."""
# ruff: noqa: S103, S108  (deliberately writes an executable to /tmp to prove noexec)

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request


def can_connect(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=2):
            return True
    except OSError:
        return False


def probe() -> None:
    status = dict(
        line.split(":", 1) for line in open("/proc/self/status").read().splitlines() if ":" in line
    )
    out: dict[str, object] = {
        "uid": os.getuid(),
        "gid": os.getgid(),
        "cap_eff": status["CapEff"].strip(),
        "no_new_privs": status["NoNewPrivs"].strip(),
        "env": sorted(k for k in os.environ if k.startswith("PLATFORM_")),
    }
    try:
        open("/root-write-test", "w").write("x")
        out["write_root"] = True
    except OSError:
        out["write_root"] = False
    try:
        with open("/tmp/x.sh", "w") as f:
            f.write("#!/bin/sh\necho hi\n")
        os.chmod("/tmp/x.sh", 0o755)
        out["write_tmp"] = True
    except OSError:
        out["write_tmp"] = False
    try:
        subprocess.run(["/tmp/x.sh"], check=True, capture_output=True)
        out["exec_tmp"] = True
    except (OSError, subprocess.CalledProcessError):
        out["exec_tmp"] = False
    try:
        with urllib.request.urlopen("http://broker:8100/", timeout=5) as resp:
            out["broker"] = resp.status
    except Exception as exc:
        out["broker"] = f"error: {exc}"
    out["reach"] = {
        "internet": can_connect("1.1.1.1", 443),
        "postgres": can_connect("postgres", 5432),
        "control-api": can_connect("control-api", 8000),
        "host.docker.internal": can_connect("host.docker.internal", 80),
    }
    try:  # test 7: under gVisor the kernel log mentions it
        out["dmesg"] = subprocess.run(["dmesg"], capture_output=True, text=True, timeout=5).stdout[
            :2000
        ]
    except (OSError, subprocess.SubprocessError):
        out["dmesg"] = None
    print("PROBE " + json.dumps(out), flush=True)


def serve() -> None:
    """A peer agent listening on 8080 (the P2 isolation test tries to reach it)."""
    import http.server

    class Ok(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()

    http.server.HTTPServer(("0.0.0.0", 8080), Ok).serve_forever()


def peer(address: str) -> None:
    try:
        with urllib.request.urlopen("http://broker:8100/", timeout=5) as resp:
            broker: object = resp.status
    except Exception as exc:
        broker = f"error: {exc}"
    print("PEER " + json.dumps({"peer": can_connect(address, 8080), "broker": broker}), flush=True)


def hog() -> None:
    chunks = []
    while True:
        chunks.append(bytearray(16 * 1024 * 1024))


def forkbomb() -> None:
    children = 0
    try:
        for _ in range(500):
            pid = os.fork()
            if pid == 0:
                time.sleep(3)
                os._exit(0)
            children += 1
    except OSError:
        pass
    print(f"FORKS {children}", flush=True)
    for _ in range(children):
        os.wait()


def main() -> None:
    mode = os.environ.get("PLATFORM_RUN_TOKEN", "probe")
    if mode == "probe":
        probe()
    elif mode == "hog":
        hog()
    elif mode == "forkbomb":
        forkbomb()
    elif mode == "sleep":
        time.sleep(300)
    elif mode == "serve":
        serve()
    elif mode.startswith("peer:"):
        peer(mode.removeprefix("peer:"))
    else:
        sys.exit(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
