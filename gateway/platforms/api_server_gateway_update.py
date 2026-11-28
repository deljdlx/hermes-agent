"""``/v1/gateway/update`` for the api_server (fork deljdlx): run ``hermes update --branch <b> --yes`` detached,
like the ``/update`` slash command, and report its progress.

Upstream refuses ``/update`` from the api_server on purpose (a key holder could make the host pull code). Here the
branch must be in an allow-list: ``api_server.update_branches`` in config.yaml, or only the branch the checkout is
already on. The run gets its own files (never the ``/update`` chat markers) so the two cannot answer for each other.
"""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

OUTPUT_TAIL = 4000


def _paths() -> dict[str, Path]:
    from hermes_constants import get_hermes_home
    home = get_hermes_home()
    return {"state": home / ".api_update_state.json", "output": home / ".api_update_output.txt",
            "exit_code": home / ".api_update_exit_code"}


def _hermes_bin() -> Optional[list[str]]:
    from gateway.run import _resolve_hermes_bin
    return _resolve_hermes_bin()


def current_branch() -> Optional[str]:
    from hermes_cli._startup_fast import project_root_str
    done = subprocess.run(["git", "-C", project_root_str(), "rev-parse", "--abbrev-ref", "HEAD"],
                          capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL, check=False)
    branch = done.stdout.strip()
    return branch if done.returncode == 0 and branch and branch != "HEAD" else None


def current_commit() -> Optional[str]:
    """Short hash of the checked-out commit: tells whether an update actually changed the code."""
    from hermes_cli._startup_fast import project_root_str
    done = subprocess.run(["git", "-C", project_root_str(), "rev-parse", "--short", "HEAD"],
                          capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL, check=False)
    commit = done.stdout.strip()
    return commit if done.returncode == 0 and commit else None


def allowed_branches() -> list[str]:
    """``api_server.update_branches`` from config.yaml, else only the branch currently checked out."""
    try:
        from hermes_cli.config import cfg_get, load_config_readonly
        configured = cfg_get(load_config_readonly(), "api_server", "update_branches", default=None)
    except Exception:
        configured = None
    if isinstance(configured, list):
        branches = [b.strip() for b in configured if isinstance(b, str) and b.strip()]
        if branches:
            return branches
    branch = current_branch()
    return [branch] if branch else []


def status() -> dict[str, Any]:
    paths = _paths()
    try:
        state = json.loads(paths["state"].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    try:
        exit_code: Optional[int] = int(paths["exit_code"].read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        exit_code = None
    try:
        output = paths["output"].read_text(encoding="utf-8", errors="replace")[-OUTPUT_TAIL:]
    except OSError:
        output = ""
    running = bool(state) and exit_code is None
    return {"running": running, "branch": state.get("branch"), "started_at": state.get("started_at"),
            "exit_code": exit_code, "output_tail": output, "allowed_branches": allowed_branches(),
            "current_branch": current_branch(), "commit": current_commit()}


def start(branch: str) -> dict[str, Any]:
    """Spawn the update outside the gateway's lifetime. Raises ValueError (branch refused) or RuntimeError."""
    if branch not in allowed_branches():
        raise ValueError(f"Branch {branch!r} is not allowed (api_server.update_branches)")
    hermes_cmd = _hermes_bin()
    if not hermes_cmd:
        raise RuntimeError("hermes command not found")
    if status()["running"]:
        raise RuntimeError("An update is already running")
    paths = _paths()
    paths["exit_code"].unlink(missing_ok=True)
    tmp = paths["state"].with_suffix(".tmp")
    tmp.write_text(json.dumps({"branch": branch, "started_at": datetime.now(UTC).isoformat(timespec="seconds")}),
                   encoding="utf-8")
    tmp.replace(paths["state"])
    cmd = " ".join(shlex.quote(p) for p in [*hermes_cmd, "update", "--branch", branch, "--yes"])
    exit_file = shlex.quote(str(paths["exit_code"]))
    script = (f"PYTHONUNBUFFERED=1 {cmd} > {shlex.quote(str(paths['output']))} 2>&1; "
              f"rc=$?; printf '%s' \"$rc\" > {exit_file}.tmp && mv -f {exit_file}.tmp {exit_file}")
    # A transient systemd unit lives outside the gateway's cgroup, so the restart the update triggers cannot kill it;
    # setsid is the fallback where no user manager answers.
    if shutil.which("systemd-run") and subprocess.run(["systemctl", "--user", "is-system-running"], capture_output=True,
                                                     timeout=10, stdin=subprocess.DEVNULL, check=False).returncode in (0, 1):
        unit = f"hermes-api-update-{datetime.now().strftime('%Y%m%d%H%M%S')}"
        argv = ["systemd-run", "--user", "--collect", "--quiet", f"--unit={unit}", "bash", "-c", script]
    else:
        setsid = shutil.which("setsid")
        argv = [setsid, "bash", "-c", script] if setsid else ["bash", "-c", script]
    # detached-spawn: ok — the update must outlive the gateway it restarts
    subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                     start_new_session=True)
    return status()
