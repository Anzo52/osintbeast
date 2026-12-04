import asyncio
import json
import sys
import types

import pytest

import helix_integration


@pytest.mark.parametrize(
    ("username", "expected"),
    [
        ("user", "user"),
        (" @user.name-1_ ", "user.name-1_"),
        ("a" * 50, "a" * 50),
    ],
)
def test_validate_username_normalizes_accepted_input(username, expected):
    assert helix_integration.validate_username(username) == expected


@pytest.mark.parametrize(
    "username",
    ["", "  ", "@", "@@user", " @@@user ", "user name", "a" * 51, "../name", None],
)
def test_validate_username_rejects_invalid_input(username):
    with pytest.raises(ValueError):
        helix_integration.validate_username(username)


def _install_fake_helix(monkeypatch, scan, left_out_error=None):
    package = types.ModuleType("helix_osint")
    package.__path__ = []
    api = types.ModuleType("helix_osint.api")
    api.scan = scan
    api.LeftOut = left_out_error or type("LeftOut", (Exception,), {})
    monkeypatch.setitem(sys.modules, "helix_osint", package)
    monkeypatch.setitem(sys.modules, "helix_osint.api", api)
    return api.LeftOut


def test_run_helix_calls_builtin_api_and_returns_json(monkeypatch):
    seen = []
    report = {
        "schema": helix_integration.HELIX_REPORT_SCHEMA,
        "username": "user",
        "accounts": [],
        "results": [],
    }

    async def fake_scan(username, **kwargs):
        seen.append((username, kwargs))
        return report

    _install_fake_helix(monkeypatch, fake_scan)

    output = helix_integration.run_helix(" @user ")

    assert seen == [(
        "user",
        {
            "sources": "builtin", "nsfw": False, "concurrency": None, "controls": None,
            "include_off": False, "recover": True, "as_browser": False,
            "purpose": "",
        },
    )]
    assert json.loads(output) == {
        "username": "user", "summary": {"found": 0, "unconfirmed": 0},
        "options": helix_integration.validate_options(),
        "accounts": [], "unconfirmed": [],
    }


def test_run_helix_times_out_and_cancels_scan(monkeypatch):
    cancelled = []

    async def slow_scan(username, **kwargs):
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.append(True)

    _install_fake_helix(monkeypatch, slow_scan)
    monkeypatch.setattr(helix_integration, "HELIX_TIMEOUT_SECONDS", 0.01)

    with pytest.raises(TimeoutError, match="Helix scan timed out"):
        helix_integration.run_helix("user")
    assert cancelled == [True]


def test_run_helix_reports_left_out_username(monkeypatch):
    left_out_error = _install_fake_helix(
        monkeypatch,
        lambda username, **kwargs: None,
    )

    async def refuse(username, **kwargs):
        raise left_out_error("username is on Helix's left-out list")

    monkeypatch.setitem(sys.modules["helix_osint.api"].__dict__, "scan", refuse)

    with pytest.raises(RuntimeError, match="left-out list"):
        helix_integration.run_helix("user")


def test_run_helix_rejects_unexpected_report(monkeypatch):
    async def fake_scan(username, **kwargs):
        return {"schema": "unknown"}

    _install_fake_helix(monkeypatch, fake_scan)

    with pytest.raises(RuntimeError, match="unsupported report"):
        helix_integration.run_helix("user")


def test_run_helix_missing_dependency_is_actionable(monkeypatch):
    monkeypatch.setitem(sys.modules, "helix_osint", None)
    monkeypatch.setitem(sys.modules, "helix_osint.api", None)

    with pytest.raises(RuntimeError, match=r"pip install.*\[helix\]"):
        helix_integration.run_helix("user")



def test_validate_helix_options_accepts_source_selection_and_tuning():
    options = helix_integration.validate_options({
        "sources": ["wmn", "maigret"],
        "nsfw": True,
        "concurrency": 25, "controls": None,
        "include_off": True,
        "recover": False,
        "as_browser": True,
        "purpose": "authorized assessment",
    })
    assert options == {
        "sources": ["wmn", "maigret"],
        "nsfw": True,
        "concurrency": 25,
        "controls": None,
        "include_off": True,
        "recover": False,
        "as_browser": True,
        "purpose": "authorized assessment",
    }


@pytest.mark.parametrize("options", [
    {"sources": ["builtin", "wmn"]},
    {"sources": ["unknown"]},
    {"concurrency": 0},
    {"concurrency": 1001},
    {"controls": 2},
    {"controls": 21},
    {"nsfw": "yes"},
    {"purpose": "x" * 501},
    {"unknown": True},
])
def test_validate_helix_options_rejects_invalid_values(options):
    with pytest.raises(ValueError):
        helix_integration.validate_options(options)


def test_run_helix_forwards_options_and_returns_confirmed_and_unconfirmed_only(monkeypatch):
    seen = []
    confirmed = {"platform": "GitHub", "url": "https://github.com/alice", "found": True}
    unconfirmed = {"platform": "Example", "url": "https://example.test/alice", "unconfirmed": True}
    async def fake_scan(username, **kwargs):
        seen.append((username, kwargs))
        return {
            "schema": helix_integration.HELIX_REPORT_SCHEMA,
            "username": username,
            "summary": {"found": 1, "unconfirmed": 1},
            "accounts": [confirmed],
            "unconfirmed": [unconfirmed],
            "results": [confirmed, unconfirmed, {"platform": "Negative", "found": False}],
        }

    _install_fake_helix(monkeypatch, fake_scan)
    options = {"sources": ["maigret"], "concurrency": 12, "purpose": "authorized test"}
    report = json.loads(helix_integration.run_helix("alice", options=options))

    assert seen[0][0] == "alice"
    assert seen[0][1]["sources"] == ["maigret"]
    assert seen[0][1]["concurrency"] == 12
    assert report["accounts"] == [confirmed]
    assert report["unconfirmed"] == [unconfirmed]
    assert "results" not in report
