"""Best-effort registration of a delivered/uploaded file into the Helm artifact ledger.

Never raises and never blocks delivery/upload: if Helm (CLI or server) is not
available, it silently returns None.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path


def find_helm_bin() -> str | None:
    env = os.environ.get("HELM_BIN")
    if env and os.path.exists(env):
        return env
    found = shutil.which("helm")
    if found:
        return found
    here = Path(__file__).resolve()
    # <code>/OpenMontage/.agents/skills/transform-batch/scripts/helm_register.py
    candidates = [
        here.parents[5] / "helm" / "helm",
        Path.home() / "Desktop" / "dev" / "code" / "helm" / "helm",
    ]
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def register_artifact(path, *, task_id: str = "", external: dict | None = None, note: str = "",
                      project: str = "", kind: str = "", session_uid: str | None = None,
                      timeout: float = 25.0) -> dict | None:
    helm = find_helm_bin()
    target = str(path or "")
    if not helm or not target or not os.path.isfile(target):
        return None
    argv = [helm, "artifact", "register", "--file", target, "--json"]
    if task_id:
        argv += ["--task", str(task_id)]
    if project:
        argv += ["--project", str(project)]
    if note:
        argv += ["--note", str(note)]
    if kind:
        argv += ["--kind", str(kind)]
    session = session_uid or os.environ.get("HELM_ARTIFACT_SESSION") or os.environ.get("HELM_SESSION_UID")
    if session:
        argv += ["--session", str(session)]
    for key, value in (external or {}).items():
        if value not in (None, ""):
            argv += ["--external", f"{key}={value}"]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            return None
        raw = (proc.stdout or "").strip()
        if not raw:
            return None
        data = None
        try:
            data = json.loads(raw)
        except Exception:
            for line in reversed(raw.splitlines()):
                try:
                    data = json.loads(line)
                    break
                except Exception:
                    continue
        if isinstance(data, dict) and data.get("ok"):
            return data
    except Exception:
        return None
    return None
