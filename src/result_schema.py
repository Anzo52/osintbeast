"""Versioned, presentation-independent observations from collection runs."""

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

SCHEMA_VERSION = "1.0"
RunStatus = Literal[
    "queued", "running", "success", "partial", "failed", "timed_out",
    "cancelled", "indeterminate",
]
FindingClassification = Literal["reported_match", "unconfirmed_match", "identity_claim"]
Uncertainty = Literal["unverified", "unconfirmed", "independently_verified"]

_STATUSES = {
    "queued", "running", "success", "partial", "failed", "timed_out",
    "cancelled", "indeterminate",
}
_CLASSIFICATIONS = {"reported_match", "unconfirmed_match", "identity_claim"}
_UNCERTAINTIES = {"unverified", "unconfirmed", "independently_verified"}


@dataclass
class Finding:
    classification: FindingClassification
    uncertainty: Uncertainty
    source_tool: str
    source_name: str
    source_url: str | None = None
    observed_at: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.classification not in _CLASSIFICATIONS or self.uncertainty not in _UNCERTAINTIES:
            raise ValueError("Invalid finding classification or uncertainty.")
        if (self.classification == "identity_claim") != (
            self.uncertainty == "independently_verified"
        ):
            raise ValueError("Identity claims require independent verification.")
        if not isinstance(self.source_tool, str) or not self.source_tool:
            raise ValueError("A source tool is required.")
        if not isinstance(self.source_name, str) or not self.source_name:
            raise ValueError("A source name is required.")
        if any(value is not None and not isinstance(value, str)
               for value in (self.source_url, self.observed_at)):
            raise ValueError("Finding URL and timestamp must be text or null.")
        if not isinstance(self.details, dict):
            raise ValueError("Finding details must be an object.")


@dataclass
class NormalizedResult:
    tool: str
    status: RunStatus
    schema_version: str = SCHEMA_VERSION
    normalization_status: Literal["complete", "partial", "not_attempted"] = "complete"
    findings: list[Finding] = field(default_factory=list)
    started_at: str | None = None
    finished_at: str | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)
    raw_output: str | None = None
    raw_output_ref: str | None = None

    def __post_init__(self):
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"Unsupported result schema version: {self.schema_version!r}")
        if not isinstance(self.tool, str) or not self.tool or self.status not in _STATUSES:
            raise ValueError("Invalid tool or run status.")
        if self.normalization_status not in {"complete", "partial", "not_attempted"}:
            raise ValueError("Invalid normalization status.")
        if not isinstance(self.findings, list) or not all(
            isinstance(item, Finding) for item in self.findings
        ):
            raise ValueError("Findings must be a list of Finding objects.")
        if any(not isinstance(items, list) or not all(isinstance(item, str) for item in items)
               for items in (self.errors, self.warnings, self.diagnostics)):
            raise ValueError("Errors, warnings and diagnostics must be lists of text.")
        if any(value is not None and not isinstance(value, str) for value in (
            self.started_at, self.finished_at, self.raw_output, self.raw_output_ref
        )):
            raise ValueError("Timestamps and raw output must be text or null.")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, allow_nan=False)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "NormalizedResult":
        if not isinstance(value, dict) or value.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("Missing or unsupported result schema version.")
        try:
            data = dict(value)
            data["findings"] = [Finding(**item) for item in data["findings"]]
            return cls(**data)
        except (KeyError, TypeError) as exc:
            raise ValueError("Invalid normalized result.") from exc

    @classmethod
    def from_json(cls, value: str) -> "NormalizedResult":
        try:
            data = json.loads(value, parse_constant=lambda _: (_ for _ in ()).throw(
                ValueError("Non-finite JSON number.")
            ))
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError("Invalid normalized result JSON.") from exc
        return cls.from_dict(data)
