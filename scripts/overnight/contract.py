"""Parse and validate the overnight contract (Markdown) into a Contract."""

from __future__ import annotations

import math
import re
import shlex
from pathlib import Path

from scripts.overnight.model import Contract, sha256_of

TOP_FIELDS = ("slug", "worktree", "dry_run_passed")
# Section name -> key that parse_contract sets when the section exists.
SECTION_KEYS = {
    "Goal": "goal",
    "Finish_Condition": "commands",
    "Permissions": "permissions",
    "Escape_Hatch": "escape_hatch",
    "Protected_Paths": "protected_paths",
}
FORBIDDEN_ITEMS = (
    "git commit",
    "git push",
    "git tag",
    "git merge",
    "gh release",
    "gh pr",
    "git add -A",
    "git add .",
    "git reset --hard",
    "git clean",
    "force",
)
DRY_RUN_MAX_HOURS = 1.0

_SLUG_RE = re.compile(r"[a-z0-9-]+")
_HEADING_RE = re.compile(r"^##\s+(\S+)\s*$")
_FENCE_RE = re.compile(r"^\s*```")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.*\S)\s*$")


class ContractError(ValueError):
    """Contract is unreadable or invalid; message lists every error."""


# --- parsing -------------------------------------------------------------


def _kv(line: str) -> tuple[str, str] | None:
    # Split on the FIRST colon only: Windows paths (D:\...) contain colons.
    key, sep, value = line.partition(":")
    key = key.strip()
    if not sep or not key or " " in key:
        return None
    return key, value.strip()


def _split_sections(lines: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """Return (top-level lines, {section name: body lines}).

    `##` lines inside a fenced block are body text, not headings.
    """
    top: list[str] = []
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    in_fence = False
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        heading = None if in_fence else _HEADING_RE.match(line)
        if heading:
            current = sections.setdefault(heading.group(1), [])
        elif current is None:
            top.append(line)
        else:
            current.append(line)
    return top, sections


def _fenced_lines(body: list[str]) -> list[str]:
    out: list[str] = []
    in_fence = False
    for line in body:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        elif in_fence and line.strip():
            out.append(line.strip())
    return out


def _bullets(body: list[str]) -> list[str]:
    items = []
    for line in body:
        match = _BULLET_RE.match(line)
        if match:
            items.append(match.group(1).strip())
    return items


def _kv_dict(lines: list[str]) -> dict[str, str]:
    pairs = (_kv(line) for line in lines if line.strip())
    return {k: v for k, v in (p for p in pairs if p)}


def parse_contract(text: str) -> dict[str, object]:
    """Parse contract Markdown into a field dict.

    Missing fields are left out of the result; validate_contract reports them.
    """
    top, sections = _split_sections(text.splitlines())
    parsed: dict[str, object] = {}
    for key, value in _kv_dict(top).items():
        if key in TOP_FIELDS:
            parsed[key] = value
    if "Goal" in sections:
        parsed["goal"] = "\n".join(sections["Goal"]).strip()
    if "Finish_Condition" in sections:
        parsed["commands"] = _fenced_lines(sections["Finish_Condition"])
    if "Permissions" in sections:
        parsed["permissions"] = _bullets(sections["Permissions"])
    if "Protected_Paths" in sections:
        parsed["protected_paths"] = [p.strip("`") for p in _bullets(sections["Protected_Paths"])]
    if "Escape_Hatch" in sections:
        hatch = _kv_dict(sections["Escape_Hatch"])
        parsed["escape_hatch"] = True
        for key in ("max_consecutive_failures", "time_limit_hours"):
            if key in hatch:
                parsed[key] = hatch[key]
    return parsed


def split_command(line: str) -> tuple[str, ...]:
    """Split one Finish_Condition line into argv (no shell involved).

    Choice: shlex.split(posix=False), then strip one pair of matching outer
    quotes from each token. posix=True treats backslash as an escape and would
    turn `D:\\vibe x\\a.py` into `D:vibe xa.py`; posix=False keeps backslashes
    literally. The cost is that posix=False leaves quotes attached to tokens,
    which the strip below undoes (so `"D:\\my dir\\a.py"` stays one argv item).
    """
    argv = []
    for tok in shlex.split(line, posix=False):
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'":
            tok = tok[1:-1]
        argv.append(tok)
    return tuple(argv)


# --- validation ----------------------------------------------------------


def _check_required(parsed: dict[str, object]) -> list[str]:
    errors = [f"missing top-level field: {name}" for name in TOP_FIELDS if name not in parsed]
    errors += [f"missing section: {sec}" for sec, key in SECTION_KEYS.items() if key not in parsed]
    return errors


def _check_slug(parsed: dict[str, object]) -> list[str]:
    slug = parsed.get("slug")
    if slug is None or _SLUG_RE.fullmatch(str(slug)):
        return []
    return [f"slug must fully match [a-z0-9-]+: {slug!r}"]


def _check_worktree(parsed: dict[str, object], allowed_root: Path) -> list[str]:
    raw = parsed.get("worktree")
    if raw is None:
        return []
    if not str(raw).strip():
        return ["worktree is empty"]
    try:
        # resolve() collapses `..` and follows symlinks, so neither can escape.
        resolved = Path(str(raw)).resolve()
        resolved.relative_to(Path(allowed_root).resolve())
    except ValueError:
        return [f"worktree is outside allowed root {allowed_root}: {raw}"]
    except OSError as exc:
        return [f"worktree cannot be resolved: {raw} ({exc})"]
    return []


def _check_commands(parsed: dict[str, object]) -> list[str]:
    if "commands" not in parsed:
        return []
    lines: list[str] = parsed["commands"]  # type: ignore[assignment]
    if not lines:
        return ["Finish_Condition has no commands"]
    errors = []
    for line in lines:
        try:
            split_command(line)
        except ValueError as exc:
            errors.append(f"Finish_Condition command cannot be split ({exc}): {line!r}")
    return errors


def _parse_number(parsed: dict[str, object], key: str, kind: type) -> tuple[float | None, str]:
    if key not in parsed:
        return None, f"Escape_Hatch is missing {key}"
    try:
        value = kind(str(parsed[key]))
    except ValueError:
        return None, f"{key} is not a valid {kind.__name__}: {parsed[key]!r}"
    if not math.isfinite(value):
        return None, f"{key} must be finite: {parsed[key]!r}"
    return value, ""


def _parse_dry_run(parsed: dict[str, object]) -> tuple[bool | None, list[str]]:
    if "dry_run_passed" not in parsed:
        return None, []
    text = str(parsed["dry_run_passed"]).strip().lower()
    if text not in ("true", "false"):
        return None, [f"dry_run_passed must be true or false: {parsed['dry_run_passed']!r}"]
    return text == "true", []


def _check_escape_hatch(parsed: dict[str, object]) -> list[str]:
    if "escape_hatch" not in parsed:
        return []
    errors: list[str] = []
    fails, err = _parse_number(parsed, "max_consecutive_failures", int)
    if err:
        errors.append(err)
    elif fails is not None and fails < 1:
        errors.append(f"max_consecutive_failures must be >= 1: {fails}")
    hours, err = _parse_number(parsed, "time_limit_hours", float)
    if err:
        errors.append(err)
    elif hours is not None and hours <= 0:
        errors.append(f"time_limit_hours must be > 0: {hours}")
    dry, dry_errors = _parse_dry_run(parsed)
    errors += dry_errors
    if dry is False and hours is not None and hours > DRY_RUN_MAX_HOURS:
        errors.append(
            f"time_limit_hours must be <= {DRY_RUN_MAX_HOURS:g} "
            f"while dry_run_passed is false: {hours:g}"
        )
    return errors


def _check_permissions(parsed: dict[str, object]) -> list[str]:
    if "permissions" not in parsed:
        return []
    text = "\n".join(parsed["permissions"])  # type: ignore[arg-type]
    missing = [item for item in FORBIDDEN_ITEMS if item not in text]
    return [f"Permissions must mention forbidden item: {item}" for item in missing]


def _norm_path(value: str) -> str:
    value = value.replace("\\", "/").strip()
    return value[2:] if value.startswith("./") else value


def _check_protected(parsed: dict[str, object]) -> list[str]:
    paths = parsed.get("protected_paths")
    # Slug-dependent: skip when slug is absent or invalid (reported separately).
    if paths is None or "slug" not in parsed or _check_slug(parsed):
        return []
    self_path = f".overnight/{parsed['slug']}/contract.md"
    if self_path not in {_norm_path(p) for p in paths}:  # type: ignore[attr-defined]
        return [f"Protected_Paths must include the contract file itself: {self_path}"]
    return []


def validate_contract(parsed: dict[str, object], *, allowed_root: Path) -> list[str]:
    """Return all validation errors; an empty list means the contract is valid."""
    errors = _check_required(parsed)
    errors += _check_slug(parsed)
    errors += _check_worktree(parsed, allowed_root)
    errors += _check_commands(parsed)
    errors += _check_escape_hatch(parsed)
    errors += _check_permissions(parsed)
    errors += _check_protected(parsed)
    if parsed.get("goal") == "":
        errors.append("Goal section is empty")
    return errors


# --- loading -------------------------------------------------------------


def _build_contract(parsed: dict[str, object], path: Path) -> Contract:
    return Contract(
        slug=str(parsed["slug"]),
        worktree=Path(str(parsed["worktree"])).resolve(),
        dry_run_passed=str(parsed["dry_run_passed"]).strip().lower() == "true",
        goal=str(parsed["goal"]),
        commands=tuple(split_command(line) for line in parsed["commands"]),  # type: ignore[attr-defined]
        permissions=tuple(parsed["permissions"]),  # type: ignore[arg-type]
        protected_paths=tuple(parsed["protected_paths"]),  # type: ignore[arg-type]
        max_consecutive_failures=int(str(parsed["max_consecutive_failures"])),
        time_limit_hours=float(str(parsed["time_limit_hours"])),
        raw_sha256=sha256_of(path),
    )


def load_contract(path: Path, *, allowed_root: Path) -> Contract:
    """Read, parse and validate a contract file; raise ContractError on any error."""
    path = Path(path)
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ContractError(f"cannot read contract {path}: {exc}") from exc
    parsed = parse_contract(text)
    errors = validate_contract(parsed, allowed_root=allowed_root)
    if errors:
        raise ContractError("invalid contract:\n" + "\n".join(f"- {e}" for e in errors))
    return _build_contract(parsed, path)
