import asyncio
import json
import re

HELIX_TIMEOUT_SECONDS = 300
HELIX_REPORT_SCHEMA = "helix.scan.v1"
HELIX_SOURCES = {"builtin", "wmn", "sherlock", "maigret", "fediverse", "all"}


def validate_username(username: str) -> str:
    if not isinstance(username, str):
        raise ValueError("A username is required.")
    username = username.strip()
    if username.startswith("@"):
        username = username[1:]
    if not username or len(username) > 50 or not re.fullmatch(r"[A-Za-z0-9_.-]+", username):
        raise ValueError(
            "Use a username of up to 50 letters, digits, dots, underscores or hyphens."
        )
    return username


def validate_options(options=None) -> dict:
    """Validate the supported Helix library options supplied by the UI."""
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise ValueError("Helix options must be an object.")
    allowed = {"sources", "nsfw", "concurrency", "controls", "include_off", "recover", "as_browser", "purpose"}
    unknown = set(options) - allowed
    if unknown:
        raise ValueError(f"Unsupported Helix option(s): {', '.join(sorted(unknown))}.")
    sources = options.get("sources", "builtin")
    if isinstance(sources, list):
        if not sources or any(not isinstance(item, str) or item not in HELIX_SOURCES - {"all", "builtin"} for item in sources):
            raise ValueError("Choose one or more valid Helix sources.")
        sources = list(dict.fromkeys(sources))
    elif not isinstance(sources, str) or sources not in {"builtin", "all"}:
        raise ValueError("Helix sources must be builtin, all, or a list of individual sources.")
    normalized = {"sources": sources}
    for name in ("nsfw", "include_off", "recover", "as_browser"):
        value = options.get(name, {"nsfw": False, "include_off": False, "recover": True, "as_browser": False}[name])
        if not isinstance(value, bool):
            raise ValueError(f"Helix option {name} must be a boolean.")
        normalized[name] = value
    concurrency = options.get("concurrency")
    if concurrency in ("", None):
        concurrency = None
    elif isinstance(concurrency, bool) or not isinstance(concurrency, int) or not 1 <= concurrency <= 1000:
        raise ValueError("Helix concurrency must be an integer from 1 to 1000.")
    normalized["concurrency"] = concurrency
    controls = options.get("controls")
    if controls in ("", None):
        controls = None
    elif isinstance(controls, bool) or not isinstance(controls, int) or not 3 <= controls <= 20:
        raise ValueError("Helix verification controls must be an integer from 3 to 20.")
    normalized["controls"] = controls
    purpose = options.get("purpose", "")
    if not isinstance(purpose, str) or len(purpose) > 500:
        raise ValueError("Helix purpose must be text no longer than 500 characters.")
    normalized["purpose"] = purpose.strip()
    return normalized


async def _scan(username: str, options: dict) -> dict:
    try:
        from helix_osint.api import LeftOut, scan
    except ImportError as exc:
        raise RuntimeError(
            "Helix OSINT is required. Install it with `python -m pip install '.[helix]'`."
        ) from exc

    try:
        return await asyncio.wait_for(
            scan(username, **options),
            timeout=HELIX_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError as exc:
        raise TimeoutError(
            f"Helix scan timed out (overall limit: {HELIX_TIMEOUT_SECONDS} seconds)."
        ) from exc
    except LeftOut as exc:
        raise RuntimeError(str(exc)) from exc


def run_helix(username: str, *, options=None) -> str:
    username = validate_username(username)
    scan_options = validate_options(options)
    report = asyncio.run(_scan(username, scan_options))
    if not isinstance(report, dict) or report.get("schema") != HELIX_REPORT_SCHEMA:
        raise RuntimeError("Helix returned an invalid or unsupported report.")
    accounts = report.get("accounts", [])
    unconfirmed = report.get("unconfirmed", [])
    report_summary = report.get("summary", {})
    findings = {
        "username": report.get("username", username),
        "summary": {
            "found": report_summary.get("found", len(accounts)),
            "unconfirmed": report_summary.get("unconfirmed", len(unconfirmed)),
        },
        "options": scan_options,
        "accounts": accounts,
        "unconfirmed": unconfirmed,
    }
    try:
        return json.dumps(findings, ensure_ascii=False, indent=2)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("Helix returned a report that could not be serialized.") from exc
