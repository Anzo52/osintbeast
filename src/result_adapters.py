"""Normalize existing integration output without executing or rendering tools."""

import json

from result_schema import Finding, NormalizedResult

_TOOLS = {"helix", "maigret", "sherlock", "holehe"}
_COVERAGE_WARNING = (
    "Integration output omits routine negative checks; coverage and identity are not verified."
)


def normalize_result(
    tool: str,
    output: str | None,
    *,
    status: str = "success",
    started_at: str | None = None,
    finished_at: str | None = None,
    error: str | None = None,
    raw_output_ref: str | None = None,
) -> NormalizedResult:
    """Adapt the exact text returned or stored by an integration.

    Timestamps and references are caller-supplied; absent values remain unknown.
    """
    if tool not in _TOOLS:
        raise ValueError("Unsupported integration.")
    if output is not None and not isinstance(output, str):
        raise ValueError("Output must be text or null.")
    if error is not None and not isinstance(error, str):
        raise ValueError("Error must be text or null.")
    result = NormalizedResult(
        tool=tool, status=status, started_at=started_at, finished_at=finished_at,
        errors=[error] if error else [], raw_output=output, raw_output_ref=raw_output_ref,
        warnings=[_COVERAGE_WARNING],
    )
    if output is None:
        if status == "success":
            _malformed(result, "Successful run has no output.")
        else:
            result.normalization_status = "not_attempted"
        return result
    try:
        payload = json.loads(output, parse_constant=lambda _: (_ for _ in ()).throw(
            ValueError("Non-finite JSON number.")
        ))
    except (ValueError, RecursionError):
        _malformed(result, "Output is not valid JSON.")
        return result

    if tool == "helix":
        if not isinstance(payload, dict):
            _malformed(result, "Helix output must be an object.")
            return result
        for key, classification, uncertainty in (
            ("accounts", "reported_match", "unverified"),
            ("unconfirmed", "unconfirmed_match", "unconfirmed"),
        ):
            records = payload.get(key)
            if not isinstance(records, list):
                _malformed(result, f"Helix {key} must be a list.")
                continue
            _add_records(result, records, classification, uncertainty)
    elif not isinstance(payload, list):
        _malformed(result, "Integration output must be a list.")
    else:
        _add_records(result, payload, "reported_match", "unverified")
    return result


def _malformed(result, message):
    result.diagnostics.append(message)
    result.normalization_status = "partial"


def _add_records(result, records, classification, uncertainty):
    for record in records:
        if not isinstance(record, dict):
            _malformed(result, "Skipped a malformed finding.")
            continue
        name = record.get("platform") if result.tool == "helix" else (
            record.get("name") if result.tool == "holehe" else record.get("site")
        )
        url = record.get("url")
        if not isinstance(name, str) or not name or (url is not None and not isinstance(url, str)):
            _malformed(result, "Skipped a finding with invalid source attribution.")
            continue
        if result.tool == "holehe" and record.get("exists") is not True:
            _malformed(result, "Skipped a Holehe finding without a positive result.")
            continue
        if result.tool in {"maigret", "sherlock"} and (
            not isinstance(record.get("status"), str)
            or record["status"].casefold() != "claimed"
        ):
            _malformed(result, "Skipped a finding without a claimed status.")
            continue
        result.findings.append(Finding(
            classification=classification, uncertainty=uncertainty,
            source_tool=result.tool, source_name=name, source_url=url or None,
            details=record,
        ))
        if record.get("error"):
            result.warnings.append("A reported finding includes an upstream error; inspect its details.")
