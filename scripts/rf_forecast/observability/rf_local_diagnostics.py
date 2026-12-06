"""Persist RF-owned failure facts separately from its machine streams."""

from __future__ import annotations

import builtins
from rf_forecast.common.runtime_layout import runtime_directory

from collections.abc import Iterator
from datetime import datetime, timezone
from errno import errorcode
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
from time import monotonic, sleep
from typing import Any, Literal, get_args

from rf_forecast.common.owner_atomic_io import native_path, open_regular_file, separate_partial_line
from rf_forecast.common.owner_file_lock import OwnerFileLock


_TRACEBACK = "Traceback (most recent call last):"
_FRAME = re.compile(r'^  File "([^"]+)", line ([0-9]+)')
_ERROR_LINE = re.compile(
    r"^([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)(?::(?=\s|$)(?: \[Errno ([0-9]{1,5})\])?|$)",
    re.ASCII,
)


def state_dir() -> Path:
    parent = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_STATE_HOME")
    return (Path(parent) if parent else Path.home() / ".local/state") / "revenue-forecast"


def child_traceback_facts(stderr: str | None, *, source: str | None = None) -> list[dict[str, str | int]]:
    """Read exception structure from the tail without retaining untrusted text."""
    if not stderr:
        return []
    facts: list[dict[str, str | int]] = []
    in_trace = saw_frame = False
    frame_line = None
    for line in stderr.splitlines():
        if line == _TRACEBACK:
            in_trace = True
            saw_frame = False
            frame_line = None
        elif in_trace and line.startswith("  File "):
            saw_frame = True
            frame = _FRAME.match(line)
            if source is not None and frame and frame[1].replace("\\", "/").rsplit("/", 1)[-1] == source:
                frame_line = int(frame[2])
        elif in_trace and saw_frame and (match := _ERROR_LINE.match(line)):
            name, raw_errno = match.groups()
            if len(name) <= 96:
                fact: dict[str, str | int] = {"type": name}
                exception = getattr(builtins, name, None)
                if (isinstance(exception, type) and issubclass(exception, OSError)
                        and raw_errno and int(raw_errno) in errorcode):
                    fact["errno"] = int(raw_errno)
                if source is not None and frame_line is not None:
                    fact.update(file=source, line=frame_line)
                facts.append(fact)
            in_trace = False
    return facts



_LOG_BYTES = 1024 * 1024
_LOG_LOCK_WAIT = 1.0
_LOG_BYTES_ENV = "RF_LOCAL_DIAGNOSTICS_LOG_BYTES"
_LOG_GENERATIONS = 3
_LOG_GENERATIONS_ENV = "RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS"
_LOG_LOCK_WAIT_ENV = "RF_LOCAL_DIAGNOSTICS_LOCK_WAIT"


def _bounded_setting(name: str, default: float, minimum: float, maximum: float, cast):
    """Read one operator knob, clamped so a bad value can never disable retention."""
    raw = os.environ.get(name, "").strip()
    try:
        value = cast(raw)
    except (TypeError, ValueError):
        return default
    return min(max(value, minimum), maximum)


def log_limit_bytes() -> int:
    """Bounded rotation threshold; dense diagnostics may lower it deliberately."""
    return int(_bounded_setting(_LOG_BYTES_ENV, _LOG_BYTES, 512, 64 * 1024 * 1024, int))


def log_generations() -> int:
    """Bounded count of retained archives; 3 keeps the shipped rotation shape.

    The default is deliberately the historical three-generation layout, so the
    shipped behaviour and its on-disk footprint are unchanged. Raising it trades
    disk for longer local history, which is what the compliance rollover suite
    needs when it asks for at least five archives.
    """
    return int(_bounded_setting(_LOG_GENERATIONS_ENV, _LOG_GENERATIONS, 2, 16, int))


def log_lock_wait_seconds() -> float:
    """Bounded writer wait so a locked peer can never stall a business call."""
    return _bounded_setting(_LOG_LOCK_WAIT_ENV, _LOG_LOCK_WAIT, 0.05, 30.0, float)

# Disjoint folding tokens: horizontal whitespace vs newline breaks never overlap,
# preventing catastrophic backtracking on repeated whitespace or escape sequences.
_NL = r"(?:\r\n|\r|\n|\\r\\n|\\r|\\n)"
_HS = r"(?:[ \t]++|\\t)"
_SEP = r"(?>(?:" + _HS + r"++(?:" + _NL + _HS + r"++)*+|(?:" + _NL + _HS + r"++)++))"
_FOLD_CONT = r"(?>(?:" + _HS + r"*+(?:" + _NL + _HS + r"++)++))"
_VALUE = r"(?>(?:[^\s,;\"'<>\\]++|\\(?![rnt]))++)"
_BEARER_VAL = r"(?>(?:[^\s,;\"'<>\\\[\]]++|\\(?![rnt]))++)"
_DQUOTED_VAL = r'"(?>(?:[^"\\\r\n]++|\\.)*+)"'
_SQUOTED_VAL = r"'(?>(?:[^'\\\r\n]++|\\.)*+)'"
_EJQUOTED_VAL = r'\\"(?>(?:[^"\\\r\n]++|\\\\.|\\[^"\\])*+)\\"'
_AUTH_DQUOTED = r'"(?>(?:[^"\\\r\n]++|\\.|(?:\r\n|\r|\n)[ \t]++)*+)"'
_AUTH_SQUOTED = r"'(?>(?:[^'\\\r\n]++|\\.|(?:\r\n|\r|\n)[ \t]++)*+)'"
_AUTH_KV_VAL = (
    r"(?:" + _AUTH_DQUOTED + r"|" + _AUTH_SQUOTED + r"|" + _EJQUOTED_VAL
    + r"|(?>(?:[^\s,\"'<>\\}]++|\\(?![rnt]))++))"
)
_AUTH_KV = r"[A-Za-z][A-Za-z0-9_.-]*+=[ \t]*+(?!=)" + _AUTH_KV_VAL
_AUTH_PARAM_SEP = r"(?>(?:[ \t]*+,(?:" + _SEP + r")?+|" + _SEP + r"))"
_AUTH_KV_CONT = r"(?:" + _AUTH_PARAM_SEP + _AUTH_KV + r")"
_CRED_KEY = (
    r"(?:[A-Za-z0-9_-]*[-_])?"
    r"(?:api[-_]?key|(?:secret[-_]?)?access[-_]?key|secret[-_]?key|private[-_]?key"
    r"|token|password|secret|credential)"
)
_PROSE_BEARER_WORD = (
    r"(?-i:(?:[a-z]{1,19}|[A-Z][a-z]{1,18}|[A-Z]{1,6}))"
    r"(?=$|[\s,;!?)\]'\"<>]|[.:](?=$|\s))"
)
_BEARER_DQUOTED = r'"(?![\s,}\]:])(?>(?:[^"\\\r\n]++|\\.)++)"'
_BEARER_SQUOTED = r"'(?![\s,}\]:])(?>(?:[^'\\\r\n]++|\\.)++)'"
_BEARER_EJQUOTED = r'\\"(?![\s,}\]:])(?>(?:[^"\\\r\n]++|\\\\.|\\[^"\\])++)\\"'
_NL_AT = re.compile(_NL)
_HS_AT = re.compile(_HS + r"+")
_EJQUOTED_AT = re.compile(_EJQUOTED_VAL)
_COOKIE_HEADER = re.compile(
    r"(?i)\b(?:set-cookie|cookie)(?P<key_quote>\\\"|[\"'])?[ \t]*:[ \t]*(?:" + _NL + _HS + r"+)*"
)
# Any Authorization header value: raw, folded, multi-param (AWS4/Digest), or JSON/Python quoted.
_AUTH = re.compile(
    r"(?i)(?P<prefix>\b(?:proxy-)?authorization(?:\\\"|[\"'])?[ \t]*:[ \t]*(?:" + _NL + _HS + r"+)*)"
    r"(?:(?P<dquote>" + _AUTH_DQUOTED + r")"
    r"|(?P<squote>" + _AUTH_SQUOTED + r")"
    r"|(?P<ejquote>" + _EJQUOTED_VAL + r")"
    r"|(?P<raw>(?:[A-Za-z][A-Za-z0-9_.+-]*" + _SEP + r")?"
    r"(?:" + _AUTH_KV + r"(?:" + _AUTH_KV_CONT + r")*"
    r"|(?:" + _AUTH_DQUOTED + r"|" + _AUTH_SQUOTED + r"|" + _EJQUOTED_VAL + r"|[\"']?" + _VALUE + r")"
    r"(?:" + _FOLD_CONT + _VALUE + r")*)))"
)
# A bare "Bearer <token>" without a header name; plain financial/English prose
# such as "Bearer shares" or "bearer bond" must survive untouched.
_BEARER = re.compile(
    r"(?i)(?P<prefix>\bbearer" + _SEP + r")"
    + r"(?:(?P<dquote>" + _BEARER_DQUOTED + r")"
    + r"|(?P<squote>" + _BEARER_SQUOTED + r")"
    + r"|(?P<ejquote>" + _BEARER_EJQUOTED + r")"
    + r"|(?!" + _PROSE_BEARER_WORD + r")(?P<raw>(?:[\"'](?![\s,}\]:]))?" + _BEARER_VAL
    + r"(?:" + _FOLD_CONT + _BEARER_VAL + r")*))"
)
# A bare "Basic <token>" only when the token looks like a Base64 credential;
# plain prose such as "Basic earnings per share" or "Basic EPS_2026" stays untouched.
_BASIC = re.compile(
    r"(?i)\bbasic" + _SEP
    + r"(?=[A-Za-z0-9+/=]{16,}(?![A-Za-z0-9_]))(?=[A-Za-z0-9+/=]*[0-9+/=])"
    + r"[A-Za-z0-9+/=]{16,}(?:" + _FOLD_CONT + r"[A-Za-z0-9+/=]+)*"
)
_USERINFO = re.compile(r"(?i)(?<![A-Za-z0-9+.-])([a-z][a-z0-9+.-]{0,31}://)[^/@\s\"'<>]+@")
_CREDENTIAL = re.compile(
    r"(?i)(?P<prefix>(?<![A-Za-z0-9_-])" + _CRED_KEY + r"\b(?:\\\"|[\"'])?[ \t]*[:=][ \t]*)"
    r"(?:(?P<dquote>" + _DQUOTED_VAL + r")"
    r"|(?P<squote>" + _SQUOTED_VAL + r")"
    r"|(?P<ejquote>" + _EJQUOTED_VAL + r")"
    r"|(?P<raw>[\"']?[^\s&,;<>\"']+))"
)
_CLI_SECRET = re.compile(
    r"(?i)(?P<prefix>(?<![A-Za-z0-9_-])--" + _CRED_KEY + r"\b(?:[ \t]*=[ \t]*|[ \t]+))"
    r"(?:(?P<dquote>" + _DQUOTED_VAL + r")"
    r"|(?P<squote>" + _SQUOTED_VAL + r")"
    r"|(?P<ejquote>" + _EJQUOTED_VAL + r")"
    r"|(?P<raw>[\"']?[^\s,<>\"']+))"
)
_PREFIX = re.compile(
    r"(?<![\w])(?:(?:sk-|tvly-|gh[pousr]_|AIza)[A-Za-z0-9_-]{7,}|AKIA[0-9A-Z]{16}(?![0-9A-Za-z]))"
)
_SENSITIVE_FIELDS = re.compile(
    r"(?i)(?:authorization|proxy-authorization|cookie|set-cookie|" + _CRED_KEY + r")"
)
_SYMBOL = re.compile(r"(?:[\w.<>-]{1,160}|<frozen [\w.]{1,120}>)", re.ASCII)
_CLI_NATIVE_CODE = re.compile(r"[a-zA-Z][a-zA-Z0-9_.-]{0,128}")
CliSideEffect = Literal["not_started", "unknown"]


def is_cli_native_code(value: object) -> bool:
    return isinstance(value, str) and _CLI_NATIVE_CODE.fullmatch(value) is not None


def _replace_quoted_or_raw(match: re.Match[str]) -> str:
    prefix = match.group("prefix")
    if match.group("dquote") is not None:
        return f'{prefix}"[REDACTED]"'
    if match.group("squote") is not None:
        return f"{prefix}'[REDACTED]'"
    if match.groupdict().get("ejquote") is not None:
        return f'{prefix}\\"[REDACTED]\\"'
    return f"{prefix}[REDACTED]"


def _replace_bearer(match: re.Match[str]) -> str:
    prefix = match.group("prefix")
    if match.group("dquote") is not None:
        return f'{prefix}"[REDACTED]"'
    if match.group("squote") is not None:
        return f"{prefix}'[REDACTED]'"
    if match.group("ejquote") is not None:
        return f'{prefix}\\"[REDACTED]\\"'
    return "[REDACTED]"


def _nl_end(text: str, pos: int) -> int:
    match = _NL_AT.match(text, pos)
    return match.end() if match is not None else -1


def _fold_end(text: str, pos: int) -> int:
    nl_end = _nl_end(text, pos)
    if nl_end < 0:
        return -1
    hs = _HS_AT.match(text, nl_end)
    return hs.end() if hs is not None else -1


def _is_word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _open_quote(text: str, idx: int) -> str | None:
    ch = text[idx]
    if ch == '"':
        return '"'
    if ch == "'" and (idx == 0 or not _is_word_char(text[idx - 1])):
        return "'"
    return None


def _advance_quote_state(text: str, start: int, end: int, quote: str | None) -> str | None:
    i = start
    while i < end:
        ch = text[i]
        if ch in "\r\n":
            quote = None
            i += 1
        elif quote is None:
            quote = _open_quote(text, i)
            i += 1
        elif ch == "\\":
            i += 2
        else:
            if ch == quote:
                quote = None
            i += 1
    return quote


def _is_closing_quote_at(text: str, pos: int) -> bool:
    nxt = pos + 1
    return nxt >= len(text) or text[nxt] in " \t\r\n,}])"


def _effective_enclosing_quote(text: str, match_start: int, quote: str | None) -> str | None:
    if quote is None:
        return None
    if match_start > 0 and text[match_start - 1] == quote:
        return quote
    if quote == '"':
        return '"'
    return None


def _scan_quoted_literal(text: str, start: int) -> int:
    quote = text[start]
    i, limit = start + 1, len(text)
    while i < limit:
        ch = text[i]
        if ch == "\\":
            i += 2
        elif ch == quote:
            return i + 1
        elif ch in "\r\n":
            folded = _fold_end(text, i)
            if folded < 0:
                return -1
            i = folded
        else:
            i += 1
    return -1


def _step_cookie_escape(text: str, pos: int, enclosing_quote: str | None) -> int:
    folded = _fold_end(text, pos)
    if folded >= 0:
        return folded
    if _nl_end(text, pos) >= 0:
        return -1
    if text[pos] == "\\" and enclosing_quote is not None:
        return pos + 2
    return pos + 1


def _scan_cookie_value(text: str, start: int, enclosing_quote: str | None) -> int:
    i, limit = start, len(text)
    while i < limit:
        ch = text[i]
        if ch in "\r\n\\":
            nxt = _step_cookie_escape(text, i, enclosing_quote)
            if nxt < 0:
                return i
            i = nxt
            continue
        if ch == enclosing_quote and _is_closing_quote_at(text, i):
            return i
        i += 1
    return limit


def _cookie_replacement(
    text: str, val_start: int, key_quote: str | None, enclosing_quote: str | None,
) -> tuple[str, int]:
    if key_quote == '\\"' and (ej := _EJQUOTED_AT.match(text, val_start)) is not None:
        return '\\"[REDACTED]\\"', ej.end()
    if key_quote in {'"', "'"} and val_start < len(text) and text[val_start] in "\"'":
        end = _scan_quoted_literal(text, val_start)
        if end >= 0:
            q = text[val_start]
            return f"{q}[REDACTED]{q}", end
    end = _scan_cookie_value(text, val_start, enclosing_quote)
    return ("[REDACTED]" if end > val_start else ""), end


def _redact_cookie_headers(text: str) -> str:
    if "cookie" not in text.lower():
        return text
    out: list[str] = []
    cursor, quote = 0, None
    for match in _COOKIE_HEADER.finditer(text):
        if match.start() < cursor:
            continue
        key_quote = match.group("key_quote")
        quote = _advance_quote_state(
            text, cursor, match.end() if key_quote is not None else match.start(), quote,
        )
        out.append(text[cursor:match.end()])
        enclosing = None if key_quote in {'"', "'"} else _effective_enclosing_quote(text, match.start(), quote)
        repl, end = _cookie_replacement(text, match.end(), key_quote, enclosing)
        out.append(repl)
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def redact_text(value: str) -> str:
    value = _AUTH.sub(_replace_quoted_or_raw, value)
    value = _redact_cookie_headers(value)
    value = _USERINFO.sub(r"\1[REDACTED]@", value)
    value = _CREDENTIAL.sub(_replace_quoted_or_raw, value)
    value = _CLI_SECRET.sub(_replace_quoted_or_raw, value)
    value = _BEARER.sub(_replace_bearer, value)
    value = _BASIC.sub("[REDACTED]", value)
    return _PREFIX.sub("[REDACTED]", value)


def redact_facts(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {redact_text(key) if isinstance(key, str) else key:
                "[REDACTED]" if isinstance(key, str) and _SENSITIVE_FIELDS.fullmatch(key) else redact_facts(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_facts(item) for item in value]
    return value


def public_reference(value: str, kind: str) -> str:
    if redact_text(value) == value:
        return value
    return f"{kind}-{hashlib.sha256(value.encode('utf-8', errors='surrogatepass')).hexdigest()[:16]}"


def same_reference(left: object, right: object, kind: str) -> bool:
    return (isinstance(left, str) and isinstance(right, str)
            and public_reference(left, kind) == public_reference(right, kind))


def public_diagnostic(row: dict) -> dict:
    """Sanitize diagnostic values without changing ordinary occurrence IDs."""
    projected = redact_facts(row)
    for field, kind in (("run_id", "run"), ("attempt_id", "attempt"), ("step_id", "step"),
                        ("parent_step_id", "step")):
        value = row.get(field)
        if isinstance(value, str):
            projected[field] = public_reference(value, kind)
    return projected


def source_version(path: Path) -> str | None:
    try:
        return hashlib.sha256(native_path(path).read_bytes()).hexdigest()
    except (OSError, ValueError):
        return None


def _include_frames(item: dict, error: BaseException, root: Path) -> None:
    frames = []
    trace = error.__traceback__
    while trace is not None:
        code = trace.tb_frame.f_code
        path = Path(code.co_filename)
        if _SYMBOL.fullmatch(path.name) and _SYMBOL.fullmatch(code.co_name):
            local = path.is_absolute() and path.is_relative_to(root)
            frame = {
                "file": path.relative_to(root).as_posix().removeprefix("scripts/") if local else path.name,
                "line": trace.tb_lineno,
                "function": code.co_name,
            }
            frames.append(frame)
            if local and path.parent.name == "scripts":
                item.update(frame)
        trace = trace.tb_next
    if frames:
        item["frames"] = frames


def _exception_fact(error: BaseException, relation: str, root: Path) -> dict:
    item: dict = {"type": type(error).__name__, "relation": relation}
    _include_frames(item, error, root)
    if type(error) is json.JSONDecodeError:
        item.update(input_line=error.lineno, input_column=error.colno)
    if isinstance(error, OSError) and type(error.errno) is int:
        item["errno"] = error.errno
    return item


def traceback_facts(error: BaseException | None) -> list[dict]:
    """Detach real cause and context frames without locals, paths or exception values."""
    seen = set()
    trail = []
    pending = [(error, "raised")]
    root = runtime_directory()
    while pending:
        current, relation = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        cause = current.__cause__
        context = current.__context__
        if context is not None and context is not cause:
            pending.append((context, "context"))
        if cause is not None:
            pending.append((cause, "cause"))
        trail.append(_exception_fact(current, relation, root))
    return trail


_ALARMED: set[str] = set()
_ALARMED_LOCK = threading.Lock()


def warn_local_failure(operation: str) -> None:
    """Announce one unavailable diagnostic channel, at most once per process.

    A permanently broken state directory fails on every write, so the alarm is
    deduplicated per operation: the operator still learns the logger is gone, but
    a busy process cannot flood stderr with the same line.
    """
    with _ALARMED_LOCK:
        if operation in _ALARMED:
            return
        _ALARMED.add(operation)
    if sys.stderr is not None:
        try:
            sys.stderr.write(f"warning: rf_{operation}_diagnostics_unavailable\n")
        except (OSError, ValueError):
            return


def warning_memo_entries() -> frozenset[str]:
    """Snapshot the deduplicated alarm memo. Diagnostic and test support."""
    with _ALARMED_LOCK:
        return frozenset(_ALARMED)


def reset_warning_memo() -> None:
    """Return the process-wide alarm memo to its initial state.

    The memo exists so one permanently broken log cannot flood stderr, and it is
    deliberately process-wide because that flooding is process-wide too. A suite
    that drives several independent scenarios inside one process is not the case
    the memo protects against, so it gets an explicit reset instead of reaching
    into the private set and pretending the state was never shared.
    """
    with _ALARMED_LOCK:
        _ALARMED.clear()


def _segments(active: Path) -> tuple[Path, ...]:
    return (
        *(active.with_name(f"{active.name}.{index}") for index in range(log_generations(), 0, -1)),
        active.with_name(active.name + ".rotate"),
        active,
    )


def _has_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _source_coordinates(row: dict) -> dict:
    coordinates = {key: row[key] for key in ("file", "function") if _has_text(row.get(key))}
    if type(row.get("line")) is int:
        coordinates["line"] = row["line"]
    return coordinates


def _project_frames(value: object) -> list[dict] | None:
    if not isinstance(value, list):
        return None
    frames = []
    for row in value:
        if not isinstance(row, dict) or not (coordinates := _source_coordinates(row)):
            return None
        frames.append(coordinates)
    return frames


def _project_cause_fact(row: dict) -> dict:
    fact = {"type": row["type"], **_source_coordinates(row)}
    if (relation := row.get("relation")) in ("raised", "cause", "context"):
        fact["relation"] = relation
    for key in ("input_line", "input_column", "errno"):
        if type(row.get(key)) is int:
            fact[key] = row[key]
    if (frames := _project_frames(row.get("frames"))) is not None:
        fact["frames"] = frames
    return fact


def _project_cause_chain(value: object) -> list[dict] | None:
    if not isinstance(value, list):
        return None
    chain = []
    for row in value:
        if not isinstance(row, dict) or not _has_text(row.get("type")):
            return None
        chain.append(_project_cause_fact(row))
    return chain


def merge_traceback_facts(original: list[dict], candidate: list[dict]) -> list[dict] | None:
    """Combine same-occurrence projected chains, declining contradictory owner facts."""
    if len(original) != len(candidate):
        return None
    facts = []
    for before, after in zip(original, candidate, strict=True):
        shared = before.keys() & after.keys()
        if any(before[key] != after[key] for key in shared - {"frames"}):
            return None
        fact = before | after
        if "frames" in shared:
            frames = merge_traceback_facts(before["frames"], after["frames"])
            if frames is None:
                return None
            fact["frames"] = frames
        facts.append(fact)
    return facts


def _is_scope_token(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def _matches_failure_identity(detail: dict, identifier: str) -> bool:
    return (detail.get("id") == identifier
            and all(_is_scope_token(detail.get(key)) for key in ("run_id", "attempt_id", "entrypoint"))
            and is_cli_native_code(detail.get("native_code"))
            and type(detail.get("exit_code")) is int
            and detail["exit_code"] != 0)


def project_failure_copy(detail: object, identifier: str) -> dict | None:
    """Read known RF diagnostic facts regardless of transport extensions."""
    if not isinstance(detail, dict) or not _matches_failure_identity(detail, identifier):
        return None
    candidate = dict(detail)
    chain = _project_cause_chain(candidate.pop("cause_chain", None))
    if chain is not None:
        candidate["cause_chain"] = chain
    if detail.get("side_effect_state") not in get_args(CliSideEffect):
        candidate.pop("side_effect_state", None)
    return public_diagnostic(candidate)


def local_failure_copies(identifier: str) -> Iterator[dict]:
    """Cold-read each copy of this diagnostic, including interrupted rotations."""
    active = native_path(state_dir() / "logs" / "runtime-errors.jsonl")
    needle = identifier.encode("ascii")
    for path in reversed(_segments(active)):
        try:
            with open_regular_file(path) as stream:
                for line in stream:
                    # Writers use JSONL ASCII. Also decode historical JSON
                    # strings with escapes before deciding they cannot match.
                    if needle not in line and b"\\u" not in line:
                        continue
                    try:
                        if (candidate := project_failure_copy(json.loads(line), identifier)) is not None:
                            yield candidate
                    except (ValueError, RecursionError):
                        continue
        except OSError:
            continue


def _shift_archives(active: Path, generations: int) -> None:
    """Shift numbered archives upward by one slot, overwriting the oldest via replace."""
    for index in range(generations - 1, 0, -1):
        source = active.with_name(f"{active.name}.{index}")
        if source.exists():
            source.replace(active.with_name(f"{active.name}.{index + 1}"))


def _rotate_chain(active: Path, generations: int) -> None:
    """Stage `active` first so a locked active log never destroys or shifts archives.

    A leftover `.rotate` from an interrupted rotation is recovered into `.1`
    instead of being unlinked. Existing `.1..N` archives are only shifted once
    `active` has been safely moved to `.rotate`; if shifting later fails, the
    staged bytes are restored to `active` before re-raising.
    """
    pending = active.with_name(active.name + ".rotate")
    newest = active.with_name(active.name + ".1")
    if pending.exists():
        _shift_archives(active, generations)
        pending.replace(newest)
    active.replace(pending)
    try:
        _shift_archives(active, generations)
        pending.replace(newest)
    except OSError:
        if pending.exists() and not active.exists():
            pending.replace(active)
        raise


def _rotate(active: Path, incoming: int, limit: int) -> None:
    if not active.exists() or active.stat().st_size + incoming <= limit:
        return
    generations = log_generations()
    if generations != _LOG_GENERATIONS:
        _rotate_chain(active, generations)
        return
    oldest = active.with_name(active.name + ".2")
    pending = active.with_name(active.name + ".rotate")
    newest = active.with_name(active.name + ".1")
    if pending.exists():
        pending.replace(oldest if newest.exists() else newest)
    if newest.exists():
        newest.replace(pending)
    try:
        active.replace(newest)
    except OSError:
        if pending.exists():
            pending.replace(newest)
        raise
    if pending.exists():
        pending.replace(oldest)


def note_local_error(operation: str, **facts: Any) -> None:
    """Record one diagnostic fact and escalate when the recorder itself is unavailable.

    Callers that only need the fact recorded use this instead of branching on
    `record_local_error`, so a handler stays a single recognized sink call.
    """
    if not record_local_error(operation, **facts):
        warn_local_failure(operation)


def record_local_error(operation: str, *, log_path: Path | None = None,
                       log_limit: int | None = None, **facts: Any) -> bool:
    """Append one durable, sanitized RF fact with a bounded writer wait.

    ``log_path`` and ``log_limit`` are the seam the ecosystem durability suite
    drives: they point this same writer (same locking, rotation, fsync and
    interrupted-line recovery) at a scratch log. Production callers leave both
    unset, so the shipped destination and operator knobs are unchanged.
    """
    try:
        path = native_path(
            log_path if log_path is not None else state_dir() / "logs" / "runtime-errors.jsonl")
        limit = log_limit if log_limit is not None else log_limit_bytes()
        lock = OwnerFileLock(path.with_suffix(".lock"))
        deadline = monotonic() + log_lock_wait_seconds()
        while not lock.acquire():
            remaining = deadline - monotonic()
            if remaining <= 0:
                return False
            sleep(min(0.02, remaining))
        try:
            entry = public_diagnostic({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "operation": operation,
                "run_id": os.environ.get("RESEARCH_FEEDBACK_RUN_ID"),
                "attempt_id": os.environ.get("RESEARCH_FEEDBACK_ATTEMPT_ID"),
                **facts,
            })
            data = (json.dumps(entry, ensure_ascii=True) + "\n").encode("ascii")
            try:
                _rotate(path, len(data), limit)
            except OSError as error:
                entry["rotation_deferred"] = type(error).__name__
                data = (json.dumps(entry, ensure_ascii=True) + "\n").encode("ascii")
            with open_regular_file(path, append=True) as stream:
                separate_partial_line(stream)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            return True
        finally:
            lock.release()
    except (OSError, TypeError, ValueError, RuntimeError):
        return False
