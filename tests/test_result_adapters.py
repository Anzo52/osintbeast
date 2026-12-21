import json

import pytest

import helix_integration
import holehe_integration
import maigret_integration
from data.utils import database
from result_adapters import normalize_result
from result_schema import Finding, NormalizedResult


@pytest.fixture
def outputs():
    return {
        "helix": {
            "username": "sample",
            "summary": {"found": 1, "unconfirmed": 1},
            "options": {},
            "accounts": [{"platform": "Example", "url": "https://example.test/sample"}],
            "unconfirmed": [{"platform": "Other", "url": "https://other.test/sample"}],
        },
        "maigret": [
            {"site": "Example", "url": "https://example.test/sample",
             "status": "Claimed", "error": None},
        ],
        "sherlock": [
            {"site": "Example", "url": "https://example.test/sample",
             "status": "Claimed", "http_status": 200, "error": None},
        ],
        "holehe": [{"name": "Example", "domain": "example.test", "exists": True}],
    }


@pytest.mark.parametrize("tool", ["helix", "maigret", "sherlock", "holehe"])
def test_normalizes_and_round_trips_integration_output(tool, outputs):
    raw = json.dumps(outputs[tool])
    result = normalize_result(
        tool, raw, started_at="2026-01-01T00:00:00Z",
        finished_at="2026-01-01T00:01:00Z", raw_output_ref="run:42",
    )
    assert result.status == "success"
    assert result.normalization_status == "complete"
    assert result.raw_output == raw
    assert result.raw_output_ref == "run:42"
    assert result.findings[0].source_tool == tool
    assert result.findings[0].source_name == "Example"
    assert result.findings[0].classification == "reported_match"
    assert result.findings[0].uncertainty == "unverified"
    assert result.findings[0].observed_at is None
    assert result.warnings
    assert NormalizedResult.from_json(result.to_json()) == result
    assert NormalizedResult.from_dict(result.to_dict()) == result
    if tool == "helix":
        assert result.findings[1].classification == "unconfirmed_match"
        assert result.findings[1].uncertainty == "unconfirmed"


@pytest.mark.parametrize("tool", ["maigret", "sherlock", "holehe"])
def test_empty_list_is_a_success_without_findings(tool):
    result = normalize_result(tool, "[]")
    assert result.status == "success"
    assert result.findings == []


def test_empty_helix_output():
    result = normalize_result("helix", '{"accounts": [], "unconfirmed": []}')
    assert result.status == "success"
    assert result.findings == []


@pytest.mark.parametrize("output", ["", "{", "null", "{}", "[NaN]"])
def test_malformed_output_is_preserved_and_marked_partial(output):
    result = normalize_result("sherlock", output)
    assert result.status == "success"
    assert result.normalization_status == "partial"
    assert result.raw_output == output
    assert result.diagnostics


def test_partial_results_keep_good_findings_and_original_status(outputs):
    outputs["helix"]["accounts"].append({"url": "https://example.test/"})
    result = normalize_result(
        "helix", json.dumps(outputs["helix"]), status="timed_out", error="timeout"
    )
    assert result.status == "timed_out"
    assert result.normalization_status == "partial"
    assert result.errors == ["timeout"]
    assert len(result.findings) == 2
    assert result.diagnostics


@pytest.mark.parametrize("status", ["failed", "timed_out", "running", "indeterminate"])
def test_missing_output_does_not_change_non_success_status(status):
    result = normalize_result("holehe", None, status=status, error="synthetic failure")
    assert result.status == status
    assert result.normalization_status == "not_attempted"
    assert result.errors == ["synthetic failure"]
    assert result.raw_output is None


def test_missing_success_output_and_bad_records_are_not_matches():
    assert normalize_result("holehe", None).normalization_status == "partial"
    result = normalize_result("holehe", '[{"name":"Example","exists":false}, 4]')
    assert result.normalization_status == "partial"
    assert not result.findings
    assert len(result.diagnostics) == 2
    result = normalize_result("maigret", '[{"site":"Example","status":"Available"}]')
    assert not result.findings
    assert result.normalization_status == "partial"


def test_missing_helix_section_keeps_other_findings(outputs):
    del outputs["helix"]["unconfirmed"]
    result = normalize_result("helix", json.dumps(outputs["helix"]))
    assert result.normalization_status == "partial"
    assert len(result.findings) == 1


def test_schema_version_and_identity_invariants(outputs):
    data = normalize_result("holehe", json.dumps(outputs["holehe"])).to_dict()
    for version in (None, "2.0", 1):
        data["schema_version"] = version
        with pytest.raises(ValueError):
            NormalizedResult.from_dict(data)
    with pytest.raises(ValueError):
        NormalizedResult.from_json('{"schema_version": NaN}')
    with pytest.raises(ValueError):
        Finding("identity_claim", "unverified", "example", "Example")
    with pytest.raises(ValueError):
        normalize_result("unknown", "[]")
    with pytest.raises(ValueError):
        normalize_result("holehe", "[]", status="invalid")


def test_adapters_accept_existing_runner_outputs_without_changing_them(monkeypatch):
    async def helix_scan(username, options):
        return {
            "schema": "helix.scan.v1", "username": username,
            "accounts": [{"platform": "Example", "url": "https://example.test/sample"}],
            "unconfirmed": [],
        }

    class Status:
        status = "Claimed"
        error = None

    async def maigret_search(username):
        return {"Example": {"status": Status(), "url_user": "https://example.test/sample"}}

    monkeypatch.setattr(helix_integration, "_scan", helix_scan)
    monkeypatch.setattr(maigret_integration, "_search", maigret_search)
    monkeypatch.setattr(holehe_integration, "_run_holehe", lambda _: [
        {"name": "Example", "exists": True}, {"name": "Other", "exists": False},
    ])
    outputs = {
        "helix": helix_integration.run_helix("sample"),
        "maigret": maigret_integration.run_maigret("sample"),
        "holehe": holehe_integration.run_holehe("sample@example.test")["output"],
    }
    for tool, output in outputs.items():
        normalized = normalize_result(tool, output)
        assert normalized.raw_output == output
        assert normalized.status == "success"
        assert len(normalized.findings) == 1


def test_normalization_does_not_change_historical_database_run(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "history.db"))
    database.setup_database()
    raw = '[{"site":"Example","url":"https://example.test/sample","status":"Claimed","error":null}]'
    run_id = database.start_tool_run("sherlock", "sample")
    database.finish_tool_run(run_id, "success", result_text=raw)
    before = database.get_tool_run(run_id)
    _, tool, _, status, output, error, started_at, finished_at = before
    result = normalize_result(
        tool, output, status=status, error=error, started_at=started_at,
        finished_at=finished_at, raw_output_ref=f"run:{run_id}",
    )
    assert result.findings[0].source_name == "Example"
    assert result.raw_output == raw
    assert result.started_at == started_at
    assert database.get_tool_run(run_id) == before
