"""All git access for the overnight gate. The ONLY module that runs ``git``.

Rules: argument lists only (never a shell), explicit ``cwd``, UTF-8 decoding,
``core.quotepath=false``, ``GIT_TERMINAL_PROMPT=0``. The user's git config and
identity are never overridden or written; the gate never commits or pushes.
Any non-zero exit raises :class:`GitError`.
"""

from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path

# Reflog actions that move a branch with new content. Others (branch:, checkout:,
# worktree ...) are intentionally ignored.
_MOVING_ACTIONS = frozenset({"commit", "merge", "rebase", "reset", "cherry-pick", "revert"})


class GitError(RuntimeError):
    """A git command exited non-zero."""

    def __init__(self, cmd: list[str], returncode: int, stderr: str) -> None:
        self.cmd = cmd
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(f"{' '.join(cmd)} failed (exit {returncode}): {stderr.strip()}")


def _run(repo: Path, *args: str) -> tuple[list[str], int, str, str]:
    cmd = ["git", "-c", "core.quotepath=false", *args]
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    proc = subprocess.run(
        cmd, cwd=str(repo), env=env, capture_output=True, check=False
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    return cmd, proc.returncode, out, err


def _git(repo: Path, *args: str) -> str:
    """Run git in ``repo``; return stdout, raise GitError on non-zero exit."""
    cmd, code, out, err = _run(repo, *args)
    if code != 0:
        raise GitError(cmd, code, err)
    return out


def _require_aware(since: datetime) -> None:
    if since.tzinfo is None or since.utcoffset() is None:
        raise ValueError("'since' must be timezone-aware")


def _parse_git_time(text: str) -> datetime:
    """Parse a git ``iso-strict`` timestamp into a tz-aware datetime.

    git prints a trailing ``Z`` for UTC, which ``datetime.fromisoformat``
    only accepts from Python 3.11; normalise it so 3.10 works too.
    """
    raw = text.strip()
    norm = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise ValueError(f"unparseable git timestamp: {text!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"git timestamp has no UTC offset: {text!r}")
    return parsed


def head_sha(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD").strip()


def current_branch(repo: Path) -> str:
    """Short name of the checked-out branch; detached HEAD raises GitError."""
    try:
        return _git(repo, "symbolic-ref", "--short", "HEAD").strip()
    except GitError as exc:
        raise GitError(
            exc.cmd, exc.returncode, f"detached HEAD, no current branch: {exc.stderr}"
        ) from exc


def is_dirty(repo: Path) -> bool:
    """True if tracked changes OR untracked-but-not-ignored files exist.

    Files matched by .gitignore (e.g. ``.overnight/``) do not count.
    """
    return bool(_git(repo, "status", "--porcelain").strip())


def add_worktree(repo: Path, path: Path, branch: str, base_sha: str) -> None:
    """Create ``path`` as a worktree on new ``branch`` at ``base_sha``.

    git refuses (GitError) if the branch or the path already exists.
    """
    _git(repo, "worktree", "add", "-b", branch, str(path), base_sha)


def _normalize_entry(entry: str) -> str:
    norm = entry.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.rstrip("/")
    if not norm or ".." in norm.split("/"):
        raise ValueError(f"invalid protected path entry: {entry!r}")
    return norm


def _parse_name_status(raw: str) -> set[str]:
    """Parse ``diff --name-status -z``; renames/copies contribute old AND new."""
    tokens = raw.split("\0")
    found: set[str] = set()
    i = 0
    while i < len(tokens) and tokens[i]:
        status = tokens[i]
        width = 2 if status[0] in "RC" else 1
        found.update(tokens[i + 1 : i + 1 + width])
        i += 1 + width
    return found


def _parse_untracked(raw: str) -> set[str]:
    """Parse ``status --porcelain=v1 -z``; keep only ``??`` entries."""
    tokens = raw.split("\0")
    found: set[str] = set()
    i = 0
    while i < len(tokens) and tokens[i]:
        entry = tokens[i]
        if entry.startswith("??"):
            found.add(entry[3:])
        if entry[0] in "RC" or entry[1] in "RC":
            i += 1  # rename entries carry a second (origin) token
        i += 1
    return found


def changed_paths(worktree: Path, base_sha: str, paths: tuple[str, ...]) -> list[str]:
    """Sorted unique POSIX paths changed since ``base_sha`` that fall under ``paths``.

    Covers modified/deleted/type-changed/renamed (old and new) and staged-new
    files via ``diff <base>`` plus untracked files via ``status``.
    """
    entries = [_normalize_entry(p) for p in paths]
    diff = _git(worktree, "diff", "--name-status", "-z", "--find-renames", base_sha)
    status = _git(
        worktree, "status", "--porcelain=v1", "-z", "--untracked-files=all"
    )
    changed = _parse_name_status(diff) | _parse_untracked(status)
    return sorted(
        p for p in changed if any(p == e or p.startswith(e + "/") for e in entries)
    )


def branch_tip(repo: Path, branch: str) -> str:
    return _git(repo, "rev-parse", "--verify", f"refs/heads/{branch}").strip()


def list_tags(repo: Path) -> list[str]:
    return sorted(line for line in _git(repo, "tag", "--list").splitlines() if line)


def tags_created_since(repo: Path, since: datetime) -> list[str]:
    """Tags whose ``creatordate`` is later than ``since`` (sorted).

    KNOWN LIMITATION: for a LIGHTWEIGHT tag git's ``creatordate`` is the date of
    the tagged commit, not when the tag was created. A new lightweight tag on an
    old commit is therefore NOT detected here; annotated tags are. Callers that
    need certainty should also compare ``list_tags`` before/after.
    """
    _require_aware(since)
    raw = _git(
        repo,
        "for-each-ref",
        "refs/tags",
        "--format=%(refname:short)%09%(creatordate:iso-strict)",
    )
    found = []
    for line in raw.splitlines():
        name, _, date = line.partition("\t")
        if name and date and _parse_git_time(date) > since:
            found.append(name)
    return sorted(found)


def _reflog_action(subject: str) -> str:
    cut = len(subject)
    for sep in (":", "("):
        idx = subject.find(sep)
        if idx != -1:
            cut = min(cut, idx)
    return subject[:cut].strip()


def _reflog_time(selector: str) -> datetime:
    return _parse_git_time(selector[selector.rindex("@{") + 2 : -1])


def reflog_entries_since(repo: Path, ref: str, since: datetime) -> list[str]:
    """Branch-moving reflog entries of ``ref`` newer than ``since``.

    Returns ``"<action>: <message>"``-style subjects (git's ``%gs``) for actions
    commit/merge/rebase/reset/cherry-pick/revert. Missing ref or empty reflog -> [].
    """
    _require_aware(since)
    _, code, _, _ = _run(repo, "rev-parse", "--verify", "--quiet", ref)
    if code != 0:
        return []
    raw = _git(
        repo, "reflog", "show", "--date=iso-strict", "--format=%gd%x09%gs", ref
    )
    found = []
    for line in raw.splitlines():
        selector, _, subject = line.partition("\t")
        if "@{" not in selector or _reflog_action(subject) not in _MOVING_ACTIONS:
            continue
        if _reflog_time(selector) > since:
            found.append(subject)
    return found


def remote_tracking_exists(repo: Path, branch: str) -> bool:
    """True if any ``refs/remotes/<remote>/<branch>`` exists (local refs only)."""
    raw = _git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes")
    suffix = f"/{branch}"
    for ref in raw.splitlines():
        if not (ref.startswith("refs/remotes/") and ref.endswith(suffix)):
            continue
        remote = ref[len("refs/remotes/") : -len(suffix)]
        if remote and "/" not in remote:  # remote names with '/' are not supported
            return True
    return False
