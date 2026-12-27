"""Local verification loop for KeepLink: Doctor -> Launch -> Drive -> Evidence -> Cleanup.

Starts the REAL service (uvicorn + SQLite file) in a subprocess and drives the HTTP API.
Internet Archive is never contacted: all KEEPLINK_* env vars (including any IA keys) are
stripped from the child process and the worker poll interval is set to 1 hour, so tasks
stay ``pending``. Real IA archiving is a manual check (GOTCHAS 7-9).

Usage:  python scripts/verify_local.py [--evidence-dir DIR]
Exit code 0 only when every check passes and the evidence file is non-empty.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_EVIDENCE_DIR = Path(__file__).resolve().parent.parent / ".verify-evidence"
READY_TIMEOUT_SEC = 30.0
TEST_URL = "https://example.com/verify-local"


def utc_now() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def free_port() -> int:
    """Ask the OS for an unused loopback TCP port."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def doctor() -> list[str]:
    """Return problems that make this environment unfit to drive (empty = fit)."""
    problems = []
    if importlib.util.find_spec("keeplink_mcp") is None:
        problems.append("keeplink_mcp is not importable; activate .venv and `pip install -e .`")
    if importlib.util.find_spec("uvicorn") is None:
        problems.append("uvicorn is not importable in this interpreter")
    if sys.prefix == sys.base_prefix:
        problems.append("not running inside a virtualenv (GOTCHAS 6: use the project .venv)")
    return problems


def launch(workdir: Path, port: int) -> subprocess.Popen:
    """Start the service with an isolated DB/log dir and no IA credentials."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("KEEPLINK_")}
    env.update(
        KEEPLINK_DB_PATH=str(workdir / "task.db"),
        KEEPLINK_LOG_FILE=str(workdir / "archiver.log"),
        KEEPLINK_API_PORT=str(port),
        KEEPLINK_POLL_INTERVAL="3600",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "keeplink_mcp.main"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def http(method: str, base: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """Send one JSON request and return (status_code, parsed_json_body)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(  # noqa: S310
        base + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def wait_ready(base: str, proc: subprocess.Popen) -> None:
    """Block until /api/health is 200, or raise if the process dies / times out."""
    deadline = time.monotonic() + READY_TIMEOUT_SEC
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"service exited early with code {proc.returncode}")
        try:
            if http("GET", base, "/api/health")[0] == 200:
                return
        except (urllib.error.URLError, ConnectionError, OSError):
            pass
        time.sleep(0.3)
    raise RuntimeError(f"service not ready within {READY_TIMEOUT_SEC}s")


def drive(base: str) -> list[dict]:
    """Exercise the API and return one result record per check."""
    results: list[dict] = []

    def check(name: str, ok: bool, detail: object) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail, "at": utc_now()})

    code, created = http("POST", base, "/api/archive", {"url": TEST_URL})
    ok = code == 201 and created.get("status") == "pending"
    check("archive creates pending task", ok, created)
    code, again = http("POST", base, "/api/archive", {"url": TEST_URL})
    check("archive dedups same url", code == 200 and again.get("is_deduplicated") is True, again)
    task_id = created.get("task_id", "")
    code, status = http("GET", base, f"/api/status/{task_id}")
    check("status returns the task", code == 200 and status.get("task_id") == task_id, status)
    code, bad = http("POST", base, "/api/archive", {"url": "not a url"})
    check("invalid url rejected with 422", code == 422, bad)
    code, cite = http("POST", base, "/api/cite", {"url": TEST_URL, "title": "Verify"})
    check("cite returns formatted citation", code == 200 and bool(cite.get("formatted")), cite)
    code, health = http("GET", base, "/api/health")
    depth_ok = code == 200 and health["stats"]["queue_depth"] >= 1
    check("health ready, queue_depth >= 1", depth_ok, health)
    return results


def write_evidence(results: list[dict], evidence_dir: Path) -> Path:
    """Write results as JSON and fail if the file ends up empty."""
    evidence_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = evidence_dir / f"verify-{stamp}.json"
    path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    if path.stat().st_size == 0:
        raise RuntimeError(f"evidence file is empty: {path}")
    return path


def cleanup(proc: subprocess.Popen | None, workdir: Path) -> None:
    """Stop only the process tree we started and delete only our temp dir.

    On Windows the venv ``python.exe`` is a launcher that spawns the real interpreter,
    so ``terminate()`` alone leaves the child holding the SQLite files; kill the tree.
    """
    if proc is not None and proc.poll() is None:
        if sys.platform == "win32":
            subprocess.run(  # noqa: S603
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],  # noqa: S607
                capture_output=True,
                check=False,
            )
        else:
            proc.terminate()
        try:
            proc.wait(timeout=35)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    for _ in range(10):
        shutil.rmtree(workdir, ignore_errors=True)
        if not workdir.exists():
            return
        time.sleep(0.3)


def main(argv: list[str] | None = None) -> int:
    """Run the full loop; return 0 only when every check passes."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE_DIR)
    args = parser.parse_args(argv)
    problems = doctor()
    if problems:
        print("DOCTOR FAILED:\n- " + "\n- ".join(problems), file=sys.stderr)
        return 2
    workdir = Path(tempfile.mkdtemp(prefix="keeplink-verify-"))
    proc = None
    try:
        port = free_port()
        proc = launch(workdir, port)
        base = f"http://127.0.0.1:{port}"
        wait_ready(base, proc)
        results = drive(base)
        path = write_evidence(results, args.evidence_dir)
    except Exception as exc:  # noqa: BLE001 - report any failure, then clean up
        print(f"VERIFY FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        cleanup(proc, workdir)
    failed = [r["check"] for r in results if not r["ok"]]
    print(f"evidence: {path} ({path.stat().st_size} bytes)")
    print(f"checks: {len(results) - len(failed)}/{len(results)} passed")
    for name in failed:
        print(f"FAILED: {name}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
