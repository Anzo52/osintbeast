import hashlib
import hmac
import json
import logging
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import time
import traceback
import warnings
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

import checkers
import main
import tool_runs
from data.utils import database
from holehe_integration import HoleheTimeoutError

_TEST_LOGGER = logging.getLogger("test_sensitive_tool_output")


@pytest.fixture
def initialized_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "runs.db"))
    database.setup_database()


@pytest.mark.parametrize(
    ("tool", "error", "status"),
    [
        ("holehe", RuntimeError("missing dependency"), "failed"),
        ("maigret", ValueError("invalid site database"), "failed"),
        ("sherlock", RuntimeError("missing dependency"), "failed"),
        ("holehe", HoleheTimeoutError("timeout"), "timed_out"),
        ("maigret", TimeoutError(), "timed_out"),
        ("helix", TimeoutError("timed out"), "timed_out"),
        ("sherlock", TimeoutError(), "timed_out"),
    ],
)
def test_failed_runs_are_recorded(initialized_db, tool, error, status):
    def fail(_):
        raise error

    outcome, message = tool_runs.execute_tool_run(
        tool, "test", fail, sensitive_input=False
    )

    assert outcome == status
    assert message
    assert database.query_database(
        "SELECT toolName, queryText, status, resultText, errorText, "
        "startedAt IS NOT NULL, finishedAt IS NOT NULL FROM ToolRuns"
    ) == [(tool, "test", status, None, message, 1, 1)]
    assert database.list_tool_results() == []


@pytest.mark.parametrize("with_id", [False, True])
@pytest.mark.parametrize(
    "cleanup_error", [sqlite3.OperationalError("private detail"), KeyboardInterrupt("second")]
)
def test_keyboard_interrupt_is_preserved_if_failure_persistence_fails(
    initialized_db, monkeypatch, caplog, with_id, cleanup_error
):
    original = KeyboardInterrupt("stop")
    monkeypatch.setattr(
        database,
        "finish_tool_run",
        Mock(side_effect=cleanup_error),
    )

    execute = (
        tool_runs.execute_tool_run_with_id if with_id else tool_runs.execute_tool_run
    )
    with pytest.raises(KeyboardInterrupt) as raised:
        execute("maigret", "test", Mock(side_effect=original), sensitive_input=False)

    assert raised.value is original
    run_id = database.list_tool_runs()[0][0]
    database.finish_tool_run.assert_called_once_with(
        run_id, "failed", error_text="Tool run interrupted."
    )
    assert f"Could not persist interrupted tool run {run_id}" in caplog.text
    assert "private detail" not in caplog.text
    assert "second" not in caplog.text


def test_logging_failure_does_not_replace_original_interrupt(initialized_db, monkeypatch):
    original = KeyboardInterrupt("stop")
    monkeypatch.setattr(database, "finish_tool_run", Mock(side_effect=KeyboardInterrupt()))
    monkeypatch.setattr(tool_runs._LOG, "error", Mock(side_effect=KeyboardInterrupt()))

    with pytest.raises(KeyboardInterrupt) as raised:
        tool_runs.execute_tool_run(
            "maigret", "test", Mock(side_effect=original), sensitive_input=False
        )

    assert raised.value is original
    tool_runs._LOG.error.assert_called_once()


def test_interrupt_during_sensitive_run_validation_does_not_mark_run(
    initialized_db, monkeypatch
):
    run_id = database.start_tool_run("holehe", "private input")
    original = KeyboardInterrupt("stop")
    monkeypatch.setattr(database, "get_tool_run", Mock(side_effect=original))
    finish = Mock()
    monkeypatch.setattr(database, "finish_tool_run", finish)
    runner = Mock()

    with pytest.raises(KeyboardInterrupt) as raised:
        tool_runs.execute_tool_run(
            "holehe", "private input", runner, run_id=run_id, sensitive_input=True
        )

    assert raised.value is original
    finish.assert_not_called()
    runner.assert_not_called()
    assert database.query_database("SELECT status FROM ToolRuns") == [("running",)]


def test_keyboard_interrupt_during_sensitive_runner_marks_run_failed(
    initialized_db, monkeypatch
):
    monkeypatch.setattr(
        tool_runs, "_run_sensitive_runner", Mock(side_effect=KeyboardInterrupt())
    )

    with pytest.raises(KeyboardInterrupt):
        tool_runs.execute_tool_run(
            "holehe", "private", lambda _: "output", sensitive_input=True
        )

    assert database.query_database("SELECT status, errorText FROM ToolRuns") == [
        ("failed", "Tool run interrupted.")
    ]


def test_keyboard_interrupt_after_run_creation_marks_run_failed(
    initialized_db, monkeypatch
):
    monkeypatch.setattr(
        tool_runs, "_execute_tool_run", Mock(side_effect=KeyboardInterrupt())
    )

    with pytest.raises(KeyboardInterrupt):
        tool_runs.execute_tool_run(
            "maigret", "test", lambda _: "output", sensitive_input=False
        )

    assert database.query_database("SELECT status, errorText FROM ToolRuns") == [
        ("failed", "Tool run interrupted.")
    ]


@pytest.mark.parametrize("existing_run", [False, True])
@pytest.mark.parametrize("sensitive_input", [False, True])
def test_interrupted_runs_are_recorded(initialized_db, existing_run, sensitive_input):
    run_id = database.start_tool_run("helix", "[redacted]") if existing_run else None

    def interrupt(_):
        raise KeyboardInterrupt("private-user")

    with pytest.raises(KeyboardInterrupt):
        tool_runs.execute_tool_run(
            "helix", "private-user", interrupt, run_id=run_id,
            sensitive_input=sensitive_input,
        )

    assert database.query_database(
        "SELECT status, resultText, errorText, finishedAt IS NOT NULL FROM ToolRuns"
    ) == [("failed", None, "Tool run interrupted.", 1)]
    assert database.list_tool_results() == []


@pytest.mark.parametrize("with_id", [False, True])
def test_keyboard_interrupt_logs_failure_persistence_error(
    initialized_db, monkeypatch, caplog, with_id
):
    finish = Mock(side_effect=sqlite3.OperationalError("database is locked"))
    monkeypatch.setattr(database, "finish_tool_run", finish)
    execute = (
        tool_runs.execute_tool_run_with_id if with_id else tool_runs.execute_tool_run
    )
    with pytest.raises(KeyboardInterrupt, match="stop"):
        execute(
            "maigret", "alice", Mock(side_effect=KeyboardInterrupt("stop")),
            sensitive_input=False,
        )
    run_id = database.list_tool_runs()[0][0]
    finish.assert_called_once_with(
        run_id, "failed", error_text="Tool run interrupted."
    )
    assert f"Could not persist interrupted tool run {run_id}" in caplog.text
    assert "OperationalError" in caplog.text


def test_interruption_during_identity_check_does_not_finish_run(
    initialized_db, monkeypatch
):
    run_id = database.start_tool_run("helix", "[redacted]")
    monkeypatch.setattr(
        database, "get_tool_run", Mock(side_effect=KeyboardInterrupt)
    )
    finish = Mock()
    monkeypatch.setattr(database, "finish_tool_run", finish)
    with pytest.raises(KeyboardInterrupt):
        tool_runs.execute_tool_run(
            "holehe", "private@example.com", Mock(), run_id=run_id,
            sensitive_input=True,
        )
    finish.assert_not_called()
    assert database.query_database("SELECT status FROM ToolRuns") == [("running",)]


@pytest.mark.parametrize("with_id", [False, True])
@pytest.mark.parametrize("sensitive_input", [False, True])
def test_ctrl_c_after_start_commit_finalizes_new_run(
    initialized_db, monkeypatch, with_id, sensitive_input
):
    start = database.start_tool_run
    previous_handler = signal.getsignal(signal.SIGINT)

    def interrupted_start(*args):
        run_id = start(*args)
        signal.raise_signal(signal.SIGINT)
        return run_id

    monkeypatch.setattr(database, "start_tool_run", interrupted_start)
    runner = Mock()
    execute = (
        tool_runs.execute_tool_run_with_id if with_id else tool_runs.execute_tool_run
    )
    with pytest.raises(KeyboardInterrupt):
        execute("holehe", "private@example.com", runner, sensitive_input=sensitive_input)
    runner.assert_not_called()
    assert signal.getsignal(signal.SIGINT) == previous_handler
    assert database.query_database(
        "SELECT status, errorText, finishedAt IS NOT NULL FROM ToolRuns"
    ) == [("failed", "Tool run interrupted.", 1)]


@pytest.mark.parametrize("tool", ["holehe", "maigret", "helix", "sherlock"])
def test_success_run_preserves_legacy_results(initialized_db, tool):
    assert tool_runs.execute_tool_run(
        tool, "test", lambda _: "output", sensitive_input=False
    ) == (
        "success", "output"
    )
    assert database.query_database(
        "SELECT toolName, queryText, status, resultText, errorText, "
        "startedAt IS NOT NULL, finishedAt IS NOT NULL FROM ToolRuns"
    ) == [(tool, "test", "success", "output", None, 1, 1)]
    assert database.query_database(
        "SELECT toolName, queryText, resultText FROM ToolResults"
    ) == [(tool, "test", "output")]


@pytest.mark.parametrize("sensitive_input", [None, 0, "false"])
def test_sensitivity_must_be_boolean(initialized_db, sensitive_input):
    runner = Mock()
    with pytest.raises(TypeError):
        tool_runs.execute_tool_run("holehe", "private", runner, sensitive_input=sensitive_input)
    with pytest.raises(TypeError):
        tool_runs.execute_tool_run_with_id(
            "holehe", "private", runner, sensitive_input=sensitive_input
        )
    with pytest.raises(TypeError):
        tool_runs.start_tool_run("holehe", "private", sensitive_input=sensitive_input)
    runner.assert_not_called()
    assert database.list_tool_runs() == []


def test_sensitivity_is_required(initialized_db):
    runner = Mock()
    with pytest.raises(TypeError):
        tool_runs.execute_tool_run("holehe", "private", runner)
    runner.assert_not_called()
    assert database.list_tool_runs() == []


@pytest.mark.parametrize(
    ("outcome", "error"),
    [("success", None), ("failed", RuntimeError("private input error")),
     ("timed_out", TimeoutError("private input timeout"))],
)
def test_sensitive_run_redacts_persistence(initialized_db, outcome, error):
    def runner(value):
        assert value == "private input"
        if error is not None:
            raise error
        return "private input result"

    status, value = tool_runs.execute_tool_run(
        "holehe", "private input", runner, sensitive_input=True
    )
    assert status == outcome
    assert value == (
        "private input result" if error is None else str(error).replace("private input", "[redacted]")
    )
    assert database.query_database(
        "SELECT queryText, status, resultText, errorText FROM ToolRuns"
    ) == [(
        tool_runs.REDACTED, outcome,
        value if error is None else None,
        value if error is not None else None,
    )]
    assert database.query_database(
        "SELECT queryText, resultText FROM ToolResults"
    ) == ([(tool_runs.REDACTED, value)] if error is None else [])


def test_sensitive_existing_run_must_already_be_redacted(initialized_db):
    run_id = database.start_tool_run("holehe", "private input")
    runner = Mock()
    with pytest.raises(ValueError, match="redacted running record"):
        tool_runs.execute_tool_run(
            "holehe", "private input", runner, run_id=run_id, sensitive_input=True
        )
    runner.assert_not_called()
    assert database.get_tool_run(run_id)[3] == "running"


def test_sensitive_existing_redacted_run_is_completed(initialized_db):
    run_id = database.start_tool_run("holehe", tool_runs.REDACTED)
    assert tool_runs.execute_tool_run(
        "holehe", "private input", lambda value: f"result: {value}",
        run_id=run_id, sensitive_input=True,
    ) == ("success", "result: private input")
    assert database.get_tool_run(run_id)[2:6] == (
        tool_runs.REDACTED, "success", "result: private input", None
    )
    assert database.query_database(
        "SELECT queryText, resultText FROM ToolResults"
    ) == [(tool_runs.REDACTED, "result: private input")]


def test_non_text_output_is_recorded_as_a_failure(initialized_db):
    status, message = tool_runs.execute_tool_run(
        "helix", "test", lambda _: None, sensitive_input=False
    )

    assert status == "failed"
    assert message == "helix returned non-text output."
    assert database.query_database(
        "SELECT status, resultText, errorText, finishedAt IS NOT NULL FROM ToolRuns"
    ) == [("failed", None, message, 1)]
    assert database.list_tool_results() == []


def test_finish_is_atomic_if_legacy_result_insert_fails(initialized_db):
    run_id = database.start_tool_run("maigret", "test")
    with database.connect_db() as conn:
        conn.execute("DROP TABLE ToolResults")

    with pytest.raises(sqlite3.OperationalError):
        database.finish_tool_run(run_id, "success", "output")

    assert database.query_database(
        "SELECT status, resultText, finishedAt FROM ToolRuns"
    ) == [("running", None, None)]


def test_reinitializing_legacy_database_preserves_results(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    monkeypatch.setattr(database, "DB_FILE", str(path))
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE ToolResults (resultID INTEGER PRIMARY KEY AUTOINCREMENT, "
            "toolName TEXT NOT NULL, queryText TEXT NOT NULL, resultText TEXT, "
            "createdAt TEXT DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.execute("INSERT INTO ToolResults (toolName, queryText, resultText) VALUES ('holehe', 'old', 'old result')")
    database.setup_database()
    database.setup_database()

    assert database.query_database("SELECT queryText, resultText FROM ToolResults") == [
        ("old", "old result")
    ]
    assert database.query_database("SELECT * FROM ToolRuns") == []


@pytest.mark.parametrize(
    ("function", "invalid"),
    [
        (main.run_holehe_check, "bad email"),
        (main.run_maigret_check, "bad username"),
        (main.run_helix_check, "@@user"),
        (main.run_sherlock_check, "bad username"),
    ],
)
def test_invalid_input_is_not_recorded(initialized_db, capsys, function, invalid):
    function(invalid)
    assert "Input error:" in capsys.readouterr().out
    assert database.query_database("SELECT * FROM ToolRuns") == []


@pytest.mark.parametrize(
    ("choice", "identifier", "target", "result"),
    [
        (4, "-user@example.com", "run_holehe", {"output": "output"}),
        (6, "-user", "run_maigret", "output"),
        (7, "-user", "run_helix", "output"),
        (8, "-user", "run_sherlock", "output"),
    ],
)
def test_menu_accepts_leading_hyphen_identifiers(
    initialized_db, monkeypatch, choice, identifier, target, result
):
    class FakeMenu:
        def __init__(self, options, title):
            pass

        def show(self):
            return choice

    def runner(value):
        assert value == identifier
        return result

    monkeypatch.setattr(main, "TerminalMenu", FakeMenu)
    monkeypatch.setattr(checkers, "getpass", lambda prompt: identifier)
    monkeypatch.setattr(main, target, runner)

    main.main_menu()

    assert database.query_database("SELECT status FROM ToolRuns") == [("success",)]


@pytest.mark.parametrize(
    ("function", "valid", "target"),
    [
        (main.run_holehe_check, "user@example.com", "run_holehe"),
        (main.run_maigret_check, "user", "run_maigret"),
    ],
)
def test_missing_database_prevents_run(tmp_path, monkeypatch, capsys, function, valid, target):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "missing.db"))
    runner = Mock()
    monkeypatch.setattr(main, target, runner)
    function(valid)
    runner.assert_not_called()
    assert "Could not record" in capsys.readouterr().out


def test_run_finish_rejects_repeated_completion(initialized_db):
    run_id = database.start_tool_run("holehe", "test")
    database.finish_tool_run(run_id, "failed", error_text="error")
    with pytest.raises(ValueError, match="already finished"):
        database.finish_tool_run(run_id, "success", result_text="output")


def test_list_tool_runs_filters_orders_and_paginates(initialized_db):
    oldest = database.start_tool_run("holehe", "old")
    database.finish_tool_run(oldest, "success", result_text="old result")
    database.start_tool_run("maigret", "middle")
    newest = database.start_tool_run("holehe", "new")
    database.finish_tool_run(newest, "failed", error_text="failed")

    assert [row[0] for row in database.list_tool_runs(limit=2)] == [newest, newest - 1]
    assert [row[2] for row in database.list_tool_runs(
        tool_name="holehe", status="success"
    )] == ["old"]
    assert database.list_tool_runs(tool_name="holehe' OR 1=1 --") == []
    assert [row[2] for row in database.list_tool_runs(offset=2)] == ["old"]
    assert database.list_tool_runs(offset=3) == []
    with pytest.raises(ValueError):
        database.list_tool_runs(status="unknown")


def test_export_tool_runs_json_escapes_content_and_handles_empty_results(
    initialized_db,
):
    malformed = '{"broken":\n"value"'
    malformed_id = database.start_tool_run("maigret", 'user,"example"')
    database.finish_tool_run(malformed_id, "success", result_text=malformed)
    empty_id = database.start_tool_run("holehe", "empty")
    database.finish_tool_run(empty_id, "success", result_text="")

    exported = json.loads(
        database.export_tool_runs_json([malformed_id, empty_id])
    )

    assert exported[0]["input"] == "[REDACTED]"
    assert exported[0]["result"] == malformed
    assert exported[1]["result"] == ""
    included = json.loads(
        database.export_tool_runs_json([malformed_id, empty_id], include_sensitive=True)
    )
    assert included[0]["input"] == 'user,"example"'
    assert included[0]["result"] == malformed
    assert included[1]["result"] == ""


def test_export_tool_runs_json_rejects_missing_or_invalid_ids(initialized_db):
    with pytest.raises(ValueError):
        database.export_tool_runs_json([])
    with pytest.raises(ValueError):
        database.export_tool_runs_json([0])
    with pytest.raises(ValueError, match="do not exist"):
        database.export_tool_runs_json([99])


def test_history_menu_filters_and_inspects_results(
    initialized_db, monkeypatch, capsys
):
    first_id = database.start_tool_run("maigret", "first")
    success_id = database.start_tool_run("holehe", "other")
    database.finish_tool_run(success_id, "success", result_text="ok")
    failed_id = database.start_tool_run("holehe", "target")
    database.finish_tool_run(failed_id, "failed", error_text="broken output")
    choices = iter([1, 2, 6])
    answers = iter(["holehe", "failed", str(failed_id)])

    class FakeMenu:
        def __init__(self, options, title):
            assert title == "Run History"

        def show(self):
            return next(choices)

    monkeypatch.setattr("menu_utils.TerminalMenu", FakeMenu)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    main.run_history_menu()

    output = capsys.readouterr().out
    assert f"Run {failed_id} | holehe | input='[redacted]' | failed" in output
    assert "Error: 'broken output'" in output
    assert output.count(f"Run {first_id} |") == 1
    assert output.count(f"Run {success_id} |") == 1


@pytest.mark.parametrize("count", [20, 40])
def test_history_does_not_advance_past_full_last_page(
    initialized_db, monkeypatch, capsys, count
):
    for i in range(count):
        database.start_tool_run("holehe", str(i))
    choices = iter([3, 3, 6])
    monkeypatch.setattr(main, "_choose_option", lambda *args: next(choices))

    main.run_history_menu()

    output = capsys.readouterr().out
    assert "No matching runs." not in output
    assert output.count("No next page.") == (2 if count == 20 else 1)


def test_history_previous_page_uses_saved_cursors(initialized_db, monkeypatch, capsys):
    for i in range(61):
        database.start_tool_run("holehe", str(i))
    choices = iter([3, 3, 4, 6])
    monkeypatch.setattr(main, "_choose_option", lambda *args: next(choices))

    main.run_history_menu()

    output = capsys.readouterr().out
    assert output.count("Run 41 |") == 2
    assert output.count("Run 61 |") == 1
    assert output.count("Run 21 |") == 1


def test_history_filter_failure_preserves_page_and_filters(
    initialized_db, monkeypatch, capsys
):
    for i in range(25):
        database.start_tool_run("holehe", str(i))
    real_list = main.list_tool_runs

    def list_with_failure(*args, **kwargs):
        if kwargs.get("tool_name") == "maigret":
            raise sqlite3.OperationalError("temporary failure")
        return real_list(*args, **kwargs)

    choices = iter([1, 3, 6])
    answers = iter(["maigret", "success"])
    monkeypatch.setattr(main, "_choose_option", lambda *args: next(choices))
    monkeypatch.setattr(main, "list_tool_runs", list_with_failure)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    main.run_history_menu()

    output = capsys.readouterr().out
    assert "Run history query failed: temporary failure" in output
    assert "Run 5 | holehe" in output
    assert "No matching runs." not in output


def test_export_selected_runs_creates_json_with_explicit_sensitive_opt_in(
    initialized_db, monkeypatch, tmp_path, capsys
):
    result = '{"matched":\nfalse}'
    run_id = database.start_tool_run("holehe", "person@example.com")
    database.finish_tool_run(run_id, "success", result_text=result)
    output_path = tmp_path / "selected.json"
    answers = iter([str(run_id), str(output_path), "yes"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    main.export_selected_runs()

    exported = json.loads(output_path.read_text(encoding="utf-8"))
    assert exported[0]["input"] == "person@example.com"
    assert exported[0]["result"] == result
    assert output_path.stat().st_mode & 0o077 == 0
    assert f"Exported 1 run(s) to {output_path}." in capsys.readouterr().out

    original_content = output_path.read_bytes()
    answers = iter([str(run_id), str(output_path), "yes"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    main.export_selected_runs()

    assert output_path.read_bytes() == original_content
    assert "Could not export runs:" in capsys.readouterr().out


def test_export_reports_home_expansion_failure(initialized_db, monkeypatch, capsys):
    run_id = database.start_tool_run("holehe", "private")
    answers = iter([str(run_id), "~/selected.json", "no"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr(
        main.Path, "expanduser", Mock(side_effect=RuntimeError("home unavailable"))
    )

    main.export_selected_runs()

    assert "Could not export runs: home unavailable" in capsys.readouterr().out


def test_export_expands_home_and_creates_parent(initialized_db, monkeypatch, tmp_path):
    run_id = database.start_tool_run("holehe", "private")
    monkeypatch.setenv("HOME", str(tmp_path))
    answers = iter([str(run_id), "~/nested/selected.json", "no"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    main.export_selected_runs()

    exported = json.loads((tmp_path / "nested" / "selected.json").read_text())
    assert exported[0]["input"] == "[REDACTED]"


def test_export_reports_success_and_cleanup_warning(
    initialized_db, monkeypatch, tmp_path, capsys
):
    run_id = database.start_tool_run("holehe", "private")
    output_path = tmp_path / "selected.json"
    answers = iter([str(run_id), str(output_path), "yes"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    with monkeypatch.context() as patch:
        patch.setattr(main.os, "unlink", Mock(side_effect=PermissionError("denied")))
        main.export_selected_runs()

    output = capsys.readouterr().out
    assert output_path.exists()
    assert "Warning: could not remove temporary export" in output
    assert f"Exported 1 run(s) to {output_path}." in output
    assert "Could not export runs" not in output


def test_sensitive_export_refused_before_serialization(initialized_db, monkeypatch, tmp_path, capsys):
    run_id = database.start_tool_run("holehe", "private")
    output_path = tmp_path / "selected.json"
    answers = iter([str(run_id), str(output_path), "yes"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    fake_os = Mock(wraps=main.os)
    fake_os.name = "nt"
    monkeypatch.setattr(main, "os", fake_os)

    main.export_selected_runs()

    assert not output_path.exists()
    assert "Sensitive exports are disabled on Windows" in capsys.readouterr().out


def test_history_menu_filter_handles_sqlite_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "missing.db"))
    choices = iter([1, 6])
    answers = iter(["holehe", "success"])

    class FakeMenu:
        def __init__(self, options, title):
            assert title == "Run History"

        def show(self):
            return next(choices)

    monkeypatch.setattr("menu_utils.TerminalMenu", FakeMenu)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    main.run_history_menu()

    output = capsys.readouterr().out
    assert "Invalid history filter:" not in output
    assert output.count("Run history query failed: no such table: ToolRuns") == 2


@pytest.mark.parametrize(
    ("status", "result_text", "error_text"),
    [
        ("running", None, None),
        ("success", None, None),
        ("success", "output", "error"),
        ("failed", "output", "error"),
        ("failed", None, None),
        ("timed_out", "output", None),
    ],
)
def test_finish_tool_run_rejects_invalid_terminal_states(
    initialized_db, status, result_text, error_text
):
    run_id = database.start_tool_run("holehe", "test")

    with pytest.raises(ValueError):
        database.finish_tool_run(run_id, status, result_text, error_text)

    assert database.query_database(
        "SELECT status, resultText, errorText, finishedAt FROM ToolRuns"
    ) == [("running", None, None, None)]


def test_finish_tool_run_is_idempotent_for_committed_completion(initialized_db):
    run_id = database.start_tool_run("maigret", "user")

    database.finish_tool_run(run_id, "success", result_text="output")
    database.finish_tool_run(run_id, "success", result_text="output")

    assert database.get_tool_run(run_id)[3:6] == ("success", "output", None)
    assert len(database.list_tool_results()) == 1


def test_finish_tool_run_replaces_stale_reconciliation(initialized_db):
    run_id = database.start_tool_run("maigret", "user")
    with database.connect_db() as conn:
        conn.execute(
            "UPDATE ToolRuns SET startedAt = datetime('now', '-11 minutes') "
            "WHERE runID = ?",
            (run_id,),
        )

    assert database.reconcile_stale_tool_runs() == 1
    database.finish_tool_run(run_id, "success", result_text="output")
    database.finish_tool_run(run_id, "success", result_text="output")

    assert database.get_tool_run(run_id)[3:6] == ("success", "output", None)
    assert len(database.list_tool_results()) == 1


@pytest.mark.parametrize(
    ("function", "target", "value", "query_text", "result", "tool"),
    [
        (main.run_holehe_check, "run_holehe", " user@example.com ", "user@example.com", {"output": "email output"}, "holehe"),
        (main.run_maigret_check, "run_maigret", " user ", "user", "username output", "maigret"),
        (main.run_helix_check, "run_helix", " @user ", "user", "helix output", "helix"),
        (main.run_sherlock_check, "run_sherlock", " user ", "user", "sherlock output", "sherlock"),
    ],
)
def test_cli_saves_success(
    initialized_db, monkeypatch, capsys, function, target, value, query_text, result, tool
):
    def runner(actual):
        assert actual == query_text
        return result

    monkeypatch.setattr(main, target, runner)
    function(value)
    output = capsys.readouterr().out
    assert (result["output"] if isinstance(result, dict) else result) in output
    assert f"{tool.capitalize()} check saved to the database." in output
    assert database.query_database("SELECT toolName, queryText, status FROM ToolRuns") == [
        (tool, tool_runs.REDACTED, "success")
    ]


def test_cli_reports_and_records_failure(initialized_db, monkeypatch, capsys):
    monkeypatch.setattr(main, "run_maigret", Mock(side_effect=RuntimeError("dependency missing")))
    main.run_maigret_check("user")
    assert "Maigret could not run: dependency missing" in capsys.readouterr().out
    assert database.query_database("SELECT status, errorText FROM ToolRuns") == [
        ("failed", "dependency missing")
    ]


def test_sensitive_targets_are_preserved_in_results_but_not_logs_or_run_metadata(
    initialized_db, tmp_path, capfd, caplog
):
    sensitive_values = ("first@example.com", "second@example.com")
    caplog.set_level(logging.WARNING)
    ready = tmp_path / "ready"
    ready.mkdir()

    def run_with_output(value):
        print(f"stdout lookup {value}")
        print(f"stderr lookup {value}", file=sys.stderr)
        _TEST_LOGGER.addHandler(logging.FileHandler(ready / "tool.log"))
        _TEST_LOGGER.warning("logged lookup %s", value)
        (ready / ("first" if value == sensitive_values[0] else "second")).touch()
        deadline = time.monotonic() + 10
        while not (ready / "unrelated").exists():
            if time.monotonic() >= deadline:
                raise RuntimeError("Concurrent execution did not overlap.")
            time.sleep(0.01)
        return f"Found {value} ({value.replace('@', '%40')})"

    streams = (sys.stdout, sys.stderr)
    logging_disable = logging.root.manager.disable
    with ThreadPoolExecutor(max_workers=3) as executor:
        runs = [
            executor.submit(
                tool_runs.execute_tool_run,
                "holehe",
                value,
                run_with_output,
                sensitive_input=True,
            )
            for value in sensitive_values
        ]

        def unrelated_output():
            deadline = time.monotonic() + 10
            while not ((ready / "first").exists() and (ready / "second").exists()):
                if time.monotonic() >= deadline:
                    raise RuntimeError("Sensitive workers did not overlap.")
                time.sleep(0.01)
            print("unrelated stdout")
            print("unrelated stderr", file=sys.stderr)
            _TEST_LOGGER.warning("unrelated log")
            assert sys.stdout is streams[0]
            assert sys.stderr is streams[1]
            assert logging.root.manager.disable == logging_disable
            (ready / "unrelated").touch()

        unrelated = executor.submit(unrelated_output)
        outcomes = [run.result(timeout=15) for run in runs]
        unrelated.result(timeout=15)

    captured = capfd.readouterr()
    assert sys.stdout is streams[0]
    assert sys.stderr is streams[1]
    assert logging.root.manager.disable == logging_disable
    output = captured.out + captured.err
    assert "unrelated stdout" in output
    assert "unrelated stderr" in output
    assert "unrelated log" in caplog.text
    assert all(value not in output and value not in caplog.text for value in sensitive_values)
    assert all(value not in (ready / "tool.log").read_text() for value in sensitive_values)
    assert outcomes == [
        ("success", "Found first@example.com (first%40example.com)"),
        ("success", "Found second@example.com (second%40example.com)"),
    ]
    assert sorted(database.query_database(
        "SELECT queryText, resultText FROM ToolRuns ORDER BY runID"
    )) == sorted([
        ("[redacted]", "Found first@example.com (first%40example.com)"),
        ("[redacted]", "Found second@example.com (second%40example.com)"),
    ])
    assert sorted(database.query_database(
        "SELECT queryText, resultText FROM ToolResults ORDER BY resultID"
    )) == sorted([
        ("[redacted]", "Found first@example.com (first%40example.com)"),
        ("[redacted]", "Found second@example.com (second%40example.com)"),
    ])


def test_sensitive_failure_restores_parent_output_and_redacts_every_surface(
    initialized_db, capfd, caplog
):
    sensitive_value = "private@example.com"
    streams = (sys.stdout, sys.stderr)
    logging_disable = logging.root.manager.disable

    def fail_with_output(value):
        print(f"stdout {value}")
        print(f"stderr {value}", file=sys.stderr)
        _TEST_LOGGER.error("log %s", value)
        raise ValueError(f"failure for {value}")

    outcome, message = tool_runs.execute_tool_run(
        "holehe", sensitive_value, fail_with_output, sensitive_input=True
    )

    captured = capfd.readouterr()
    assert (outcome, message) == ("failed", "failure for [redacted]")
    assert sensitive_value not in captured.out + captured.err
    assert sensitive_value not in caplog.text
    assert sensitive_value not in str(database.get_tool_run(1))
    assert sys.stdout is streams[0]
    assert sys.stderr is streams[1]
    assert logging.root.manager.disable == logging_disable
    assert database.query_database(
        "SELECT queryText, errorText FROM ToolRuns"
    ) == [("[redacted]", "failure for [redacted]")]


def test_sensitive_json_keys_and_values_preserve_target_identifiers(initialized_db):
    sensitive_value = "person@example.com"
    status, output = tool_runs.execute_tool_run(
        "holehe", sensitive_value,
        lambda value: json.dumps({value: {"matched": value}}),
        sensitive_input=True,
    )
    assert status == "success"
    assert json.loads(output) == {sensitive_value: {"matched": sensitive_value}}
    assert sensitive_value not in str(database.get_tool_run(1)[:3])
    assert sensitive_value in str(database.list_tool_results())


def test_sensitive_json_key_that_matches_redaction_marker_is_preserved(initialized_db):
    sensitive_value = "person@example.com"
    status, output = tool_runs.execute_tool_run(
        "holehe", sensitive_value,
        lambda value: json.dumps({value: "first", "[redacted]": "second"}),
        sensitive_input=True,
    )
    assert status == "success"
    assert json.loads(output) == {
        sensitive_value: "first", "[redacted]": "second"
    }
    assert len(database.list_tool_results()) == 1


def test_sensitive_worker_crash_is_reported_without_leaking_input(
    initialized_db, capfd
):
    sensitive_value = "crash@example.com"

    def crash(value):
        os.write(2, value.encode())
        os._exit(1)

    status, message = tool_runs.execute_tool_run(
        "holehe", sensitive_value, crash, sensitive_input=True
    )
    assert status == "failed"
    assert message == "Sensitive tool worker exited without returning an outcome."
    assert sensitive_value not in capfd.readouterr().err
    assert sensitive_value not in str(database.get_tool_run(1))


def _send_test_response(connection, serialized_runner, query):
    if os.name == "posix":
        os.setsid()
    connection.send_bytes(query.encode())
    connection.close()


def _send_partial_response(connection, serialized_runner, query):
    if os.name == "posix":
        os.setsid()
    os.write(connection.fileno(), b"\x00\x00\x00\x64" + query.encode())
    time.sleep(60)


def _send_unredacted_response(connection, serialized_runner, query):
    if os.name == "posix":
        os.setsid()
    connection.send_bytes(json.dumps(["failure", "RuntimeError", query, []]).encode())
    connection.close()


def _send_unredacted_unexpected(connection, serialized_runner, query):
    if os.name == "posix":
        os.setsid()
    connection.send_bytes(json.dumps(["unexpected", query, query, [query]]).encode())
    connection.close()


@pytest.mark.parametrize(
    "payload",
    [
        'private@example.com invalid JSON',
        '["failure", "RuntimeError", "private@example.com", [42]]',
        '[["private@example.com"], "x"]',
        '["timeout", "TimeoutError", "private@example.com", "not a list"]',
        '["result", "x", "private@example.com"]',
    ],
)
def test_invalid_sensitive_ipc_is_safe(initialized_db, monkeypatch, capfd, caplog, payload):
    monkeypatch.setattr(tool_runs, "_sensitive_runner_worker", _send_test_response)
    status, message = tool_runs.execute_tool_run(
        "holehe", payload, lambda _: "unused", sensitive_input=True
    )
    assert (status, message) == (
        "failed", "Sensitive tool worker returned an invalid outcome."
    )
    assert "private@example.com" not in str(database.get_tool_run(1))
    assert "private@example.com" not in capfd.readouterr().out + caplog.text


def test_sensitive_ipc_error_is_redacted_again_in_parent(initialized_db, monkeypatch):
    monkeypatch.setattr(tool_runs, "_sensitive_runner_worker", _send_unredacted_response)
    status, message = tool_runs.execute_tool_run(
        "holehe", "private@example.com", lambda _: "unused", sensitive_input=True
    )
    assert (status, message) == ("failed", "[redacted]")
    assert "private@example.com" not in str(database.get_tool_run(1))


def test_sensitive_unexpected_ipc_fields_are_redacted(initialized_db, monkeypatch):
    monkeypatch.setattr(tool_runs, "_sensitive_runner_worker", _send_unredacted_unexpected)
    secret = "private@example.com"
    with pytest.raises(tool_runs.UnexpectedToolError) as raised:
        tool_runs.execute_tool_run("holehe", secret, lambda _: "unused", sensitive_input=True)
    assert secret not in "".join(traceback.format_exception(raised.value))
    assert raised.value.remote_frames == ("[redacted]",)
    assert secret not in str(database.get_tool_run(1))


def test_sensitive_worker_serialization_failure_is_safe(initialized_db, capfd, caplog):
    def fail_serialization(value):
        def fail(*args, **kwargs):
            raise ValueError(value)

        tool_runs.json.dumps = fail
        return "output"

    secret = "private@example.com"
    status, message = tool_runs.execute_tool_run(
        "holehe", secret, fail_serialization, sensitive_input=True
    )
    assert (status, message) == (
        "failed", "Sensitive tool worker exited without returning an outcome."
    )
    assert secret not in str(database.get_tool_run(1))
    captured = capfd.readouterr()
    assert secret not in captured.out + captured.err + caplog.text


@pytest.mark.skipif(os.name != "posix", reason="raw pipe framing requires POSIX")
def test_partial_sensitive_ipc_cannot_block_past_timeout(initialized_db, monkeypatch):
    monkeypatch.setattr(tool_runs, "_SENSITIVE_RUNNER_TIMEOUT_SECONDS", 1.5)
    monkeypatch.setattr(tool_runs, "_sensitive_runner_worker", _send_partial_response)
    start = time.monotonic()
    status, message = tool_runs.execute_tool_run(
        "holehe", "private@example.com", lambda _: "unused", sensitive_input=True
    )
    assert time.monotonic() - start < 5
    assert (status, message) == ("timed_out", "holehe exceeded its time limit.")
    assert database.get_tool_run(1)[3] == "timed_out"


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux process state")
@pytest.mark.parametrize("hangs", [True, False])
def test_sensitive_worker_and_descendant_are_stopped(
    initialized_db, monkeypatch, tmp_path, hangs
):
    marker = tmp_path / "pids"
    monkeypatch.setattr(tool_runs, "_SENSITIVE_RUNNER_TIMEOUT_SECONDS", 2)

    def hang(_):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        marker.write_text(f"{os.getpid()} {child.pid}")
        if hangs:
            time.sleep(60)
        return "finished"

    start = time.monotonic()
    status, message = tool_runs.execute_tool_run(
        "holehe", "private@example.com", hang, sensitive_input=True
    )
    assert time.monotonic() - start < 6
    if hangs:
        assert (status, message) == ("timed_out", "holehe exceeded its time limit.")
        assert database.get_tool_run(1)[3:6] == ("timed_out", None, message)
    else:
        assert (status, message) == ("success", "finished")
    worker_pid, child_pid = map(int, marker.read_text().split())
    for pid in (worker_pid, child_pid):
        deadline = time.monotonic() + 5
        while True:
            try:
                with open(f"/proc/{pid}/stat", encoding="utf-8") as stream:
                    state = stream.read().split(") ", 1)[1][0]
            except FileNotFoundError:
                break
            if state == "Z":
                break
            assert time.monotonic() < deadline
            time.sleep(0.01)


@pytest.mark.parametrize("failure", ["serialize", "start"])
def test_sensitive_startup_failures_are_safe(initialized_db, monkeypatch, capfd, caplog, failure):
    secret = "private@example.com"
    if failure == "serialize":
        monkeypatch.setattr(tool_runs.cloudpickle, "dumps", Mock(side_effect=ValueError(secret)))
    else:
        context = tool_runs.multiprocessing.get_context("spawn")
        process = Mock(pid=None)
        process.start.side_effect = ValueError(secret)
        monkeypatch.setattr(context, "Process", Mock(return_value=process))
        monkeypatch.setattr(tool_runs.multiprocessing, "get_context", lambda _: context)

    with pytest.raises(RuntimeError) as raised:
        tool_runs._run_sensitive_runner("holehe", lambda _: "x", secret)
    assert secret not in "".join(traceback.format_exception(raised.value))
    assert raised.value.__context__ is None
    status, message = tool_runs.execute_tool_run(
        "holehe", secret, lambda _: "x", sensitive_input=True
    )
    assert (status, message) == ("failed", "Could not isolate sensitive tool runner.")
    assert secret not in str(database.get_tool_run(1))
    captured = capfd.readouterr()
    assert secret not in captured.out + captured.err + caplog.text


@pytest.mark.parametrize("tool", ["holehe", "maigret", "helix", "sherlock"])
def test_sensitive_integration_timeout_message_is_preserved(initialized_db, tool):
    def fail(value):
        raise TimeoutError(f"{tool} timed out for {value}")

    status, message = tool_runs.execute_tool_run(
        tool, "private@example.com", fail, sensitive_input=True
    )
    assert (status, message) == ("timed_out", f"{tool} timed out for [redacted]")
    assert database.get_tool_run(1)[3:6] == ("timed_out", None, message)


def test_sensitive_sherlock_runs_preserve_worker_capacity(initialized_db, monkeypatch):
    import sherlock_integration

    slots = sherlock_integration.threading.BoundedSemaphore(1)
    monkeypatch.setattr(sherlock_integration, "_WORKER_SLOTS", slots)
    assert slots.acquire(blocking=False)
    try:
        status, message = tool_runs.execute_tool_run(
            "sherlock", "user", lambda _: "result", sensitive_input=True
        )
    finally:
        slots.release()
    assert (status, message) == ("failed", "Sherlock is busy; try again later.")


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux process state")
@pytest.mark.parametrize("abrupt", [False, True])
def test_sensitive_worker_stops_descendants_when_parent_exits(tmp_path, abrupt):
    marker = tmp_path / "processes"
    script = """
import os
import subprocess
import sys
import time
import tool_runs

def runner(marker):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(marker, "w") as stream:
        stream.write(f"{os.getpid()} {child.pid}")
    time.sleep(60)

try:
    tool_runs._run_sensitive_runner("holehe", runner, sys.argv[1])
except KeyboardInterrupt:
    pass
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(sys.path)
    parent = subprocess.Popen(
        [sys.executable, "-c", script, str(marker)],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    child_pid = worker_pid = None
    try:
        deadline = time.monotonic() + 15
        while not marker.exists() or not marker.read_text():
            assert parent.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.01)
        worker_pid, child_pid = map(int, marker.read_text().split())
        parent.send_signal(signal.SIGKILL if abrupt else signal.SIGINT)
        parent.communicate(timeout=10)
        deadline = time.monotonic() + 10
        while True:
            proc = f"/proc/{child_pid}/stat"
            try:
                with open(proc, encoding="utf-8") as stream:
                    state = stream.read().split(") ", 1)[1][0]
            except FileNotFoundError:
                break
            if state == "Z":
                break
            assert time.monotonic() < deadline
            time.sleep(0.01)
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait()
        if child_pid is not None:
            try:
                if os.getpgid(child_pid) == worker_pid:
                    os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_sensitive_json_result_preserves_target_and_schema(initialized_db):
    sensitive_value = "person/name@example.com"
    result = json.dumps(
        [
            {
                "site": "Example",
                "url": "https://example.test/person/name%40example.com",
                "status": "not found",
                "http_status": 200,
            }
        ],
        indent=2,
    )

    outcome, output = tool_runs.execute_tool_run(
        "sherlock",
        sensitive_value,
        lambda _: result,
        sensitive_input=True,
    )

    record = json.loads(output)[0]
    assert outcome == "success"
    assert record == {
        "site": "Example",
        "url": "https://example.test/person/name%40example.com",
        "status": "not found",
        "http_status": 200,
    }


def test_short_username_result_preserves_numeric_target(initialized_db):
    result = json.dumps(
        [
            {
                "site": "Example",
                "url": "https://example.test/2",
                "status": "not found",
                "http_status": 200,
            }
        ],
        indent=2,
    )

    outcome, output = tool_runs.execute_tool_run(
        "sherlock",
        "2",
        lambda _: result,
        sensitive_input=True,
    )

    record = json.loads(output)[0]
    assert outcome == "success"
    assert record == {
        "site": "Example",
        "url": "https://example.test/2",
        "status": "not found",
        "http_status": 200,
    }


@pytest.mark.parametrize("query", ["a", "2"])
def test_short_username_redaction_does_not_replace_substrings(query):
    result = json.dumps({
        "status": "data and 200",
        "url": f"https://example.test/{query}",
        "message": f"found {query}, not data or 200",
    })

    record = json.loads(tool_runs.redact_sensitive_output(result, query))

    assert record["status"] == "data and 200"
    assert record["url"] == "https://example.test/[redacted]"
    assert record["message"] == "found [redacted], not data or 200"


def test_sensitive_values_are_redacted_from_errors(
    initialized_db, monkeypatch, capsys
):
    sensitive_value = "person@example.com"
    monkeypatch.setattr(
        main,
        "run_holehe",
        Mock(side_effect=RuntimeError(f"request failed for {sensitive_value}")),
    )

    main.run_holehe_check(sensitive_value)

    output = capsys.readouterr().out
    assert sensitive_value not in output
    assert database.query_database(
        "SELECT queryText, errorText FROM ToolRuns"
    ) == [("[redacted]", "request failed for [redacted]")]


def test_sensitive_unexpected_failure_is_recorded_and_propagated(initialized_db):
    sensitive_value = "person@example.com"

    def fail(value):
        raise TypeError(f"unexpected value: {value}")

    with pytest.raises(tool_runs.UnexpectedToolError) as error:
        tool_runs.execute_tool_run(
            "holehe", sensitive_value, fail, sensitive_input=True
        )

    assert "TypeError" in str(error.value)
    assert sensitive_value not in str(error.value)
    assert "fail" in error.value.remote_frames
    assert database.query_database(
        "SELECT queryText, status, errorText FROM ToolRuns"
    ) == [("[redacted]", "failed", "holehe failed unexpectedly (TypeError).")]


def test_sensitivity_must_be_explicit():
    with pytest.raises(TypeError, match="sensitive_input"):
        tool_runs.execute_tool_run("holehe", "private", lambda _: "output")
    with pytest.raises(TypeError, match="sensitive_input"):
        tool_runs.execute_tool_run_with_id("holehe", "private", lambda _: "output")
    with pytest.raises(TypeError, match="sensitive_input"):
        tool_runs.start_tool_run("holehe", "private")


def test_execute_tool_run_with_id_preserves_result_but_redacts_query(initialized_db):
    sensitive_value = "person@example.com"
    run_id, status, output = tool_runs.execute_tool_run_with_id(
        "holehe",
        sensitive_value,
        lambda value: f"Found {value}",
        sensitive_input=True,
    )

    assert status == "success"
    assert output == f"Found {sensitive_value}"
    assert database.get_tool_run(run_id)[2:6] == (
        "[redacted]", "success", f"Found {sensitive_value}", None
    )
    assert database.query_database(
        "SELECT queryText, resultText FROM ToolResults"
    ) == [("[redacted]", f"Found {sensitive_value}")]

@pytest.mark.parametrize(
    ("menu", "prompt", "value"),
    [
        (
            checkers._run_email_check_menu,
            "Enter the email to check: ",
            "person@example.com",
        ),
        (
            checkers._run_username_check_menu,
            "Enter the username to check: ",
            "private_user",
        ),
    ],
)
def test_sensitive_inputs_use_non_echoing_prompts(monkeypatch, capsys, menu, prompt, value):
    seen = []
    monkeypatch.setattr(
        checkers,
        "getpass",
        lambda actual_prompt: seen.append(actual_prompt) or value,
    )
    runner = Mock()

    menu(runner)

    assert seen == [prompt]
    runner.assert_called_once_with(value)
    assert value not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("menu", "value"),
    [
        (checkers._run_email_check_menu, "person@example.com"),
        (checkers._run_username_check_menu, "private_user"),
    ],
)
def test_sensitive_prompt_refuses_echoing_fallback(monkeypatch, capsys, menu, value):
    input_calls = []

    def insecure_getpass(_prompt):
        warnings.warn("terminal echo is enabled", checkers.GetPassWarning)
        return input("fallback: ")

    def fallback_input(_prompt):
        input_calls.append(True)
        return value

    monkeypatch.setattr(checkers, "getpass", insecure_getpass)
    monkeypatch.setattr("builtins.input", fallback_input)
    runner = Mock()

    menu(runner)

    output = capsys.readouterr().out
    assert "Unable to securely read sensitive input" in output
    assert value not in output
    assert input_calls == []
    runner.assert_not_called()


def test_database_failure_after_execution_is_reported(initialized_db, monkeypatch, capsys):
    monkeypatch.setattr(main, "run_maigret", Mock(return_value="output"))
    monkeypatch.setattr(database, "finish_tool_run", Mock(side_effect=sqlite3.OperationalError("disk full")))
    main.run_maigret_check("user")
    output = capsys.readouterr().out
    assert "Could not record maigret run: disk full" in output
    assert "saved" not in output
    assert database.query_database("SELECT status FROM ToolRuns") == [("running",)]


def test_cli_reports_timeout_without_claiming_success(initialized_db, monkeypatch, capsys):
    monkeypatch.setattr(
        main,
        "run_maigret",
        Mock(side_effect=TimeoutError("Maigret exceeded its time limit")),
    )

    main.run_maigret_check("user")

    assert capsys.readouterr().out == (
        "Maigret timed out: Maigret exceeded its time limit\n"
    )
    assert database.query_database(
        "SELECT status, resultText, errorText FROM ToolRuns"
    ) == [("timed_out", None, "Maigret exceeded its time limit")]
    assert database.list_tool_results() == []


def test_cli_can_start_another_run_after_timeout(initialized_db, monkeypatch, capsys):
    def run(query):
        if query == "user":
            raise TimeoutError("Maigret exceeded its time limit")
        return "output"

    monkeypatch.setattr(
        main,
        "run_maigret",
        run,
    )

    main.run_maigret_check("user")
    main.run_maigret_check("another")

    assert capsys.readouterr().out == (
        "Maigret timed out: Maigret exceeded its time limit\n"
        "output\n"
        "Maigret check saved to the database.\n"
    )
    assert database.query_database(
        "SELECT status FROM ToolRuns ORDER BY runID"
    ) == [("timed_out",), ("success",)]


def test_maigret_menu_action_dispatches_username(monkeypatch):
    class FakeMenu:
        def __init__(self, options, title):
            assert "Run Maigret Check" in options

        def show(self):
            return 6

    runner = Mock()
    monkeypatch.setattr(main, "TerminalMenu", FakeMenu)
    monkeypatch.setattr(checkers, "getpass", lambda prompt: " user ")
    monkeypatch.setattr(main, "run_maigret_check", runner)
    main.main_menu()
    runner.assert_called_once_with("user")


def test_history_filter_renders_filtered_page(initialized_db, monkeypatch, capsys):
    matching_id = database.start_tool_run("holehe", "private@example.test")
    database.finish_tool_run(matching_id, "success", result_text="match")
    other_id = database.start_tool_run("maigret", "different")
    database.finish_tool_run(other_id, "failed", error_text="error")
    choices = iter((1, 6))
    inputs = iter(("holehe", "success"))
    monkeypatch.setattr(main, "_choose_option", lambda options, title: next(choices))
    monkeypatch.setattr("builtins.input", lambda prompt: next(inputs))

    main.run_history_menu()

    output = capsys.readouterr().out
    assert output.count(f"Run {matching_id} | holehe") == 2
    assert output.count(f"Run {other_id} | maigret") == 1


@pytest.mark.parametrize(
    ("consent", "expected_input", "expected_result"),
    [
        ("", "[REDACTED]", "sensitive result"),
        ("no", "[REDACTED]", "sensitive result"),
        ("yes", "private@example.test", "sensitive result"),
    ],
)
def test_export_selected_runs_obeys_sensitive_consent(
    initialized_db, monkeypatch, tmp_path, capsys,
    consent, expected_input, expected_result,
):
    run_id = database.start_tool_run("holehe", "private@example.test")
    database.finish_tool_run(run_id, "success", result_text="sensitive result")
    output_path = tmp_path / "runs.json"
    inputs = iter((str(run_id), str(output_path), consent))
    monkeypatch.setattr("builtins.input", lambda prompt: next(inputs))

    main.export_selected_runs()

    if consent == "yes" and os.name == "nt":
        assert not output_path.exists()
        assert "Sensitive exports are disabled on Windows" in capsys.readouterr().out
        return
    record = json.loads(output_path.read_text(encoding="utf-8"))[0]
    assert record["input"] == expected_input
    assert record["result"] == expected_result
    if os.name == "posix":
        assert stat.S_IMODE(output_path.stat().st_mode) == 0o600
    assert "Exported 1 run(s)" in capsys.readouterr().out


def test_sensitive_export_is_disabled_on_windows(
    initialized_db, monkeypatch, tmp_path, capsys
):
    run_id = database.start_tool_run("holehe", "private@example.test")
    database.finish_tool_run(run_id, "success", result_text="sensitive result")
    output_path = tmp_path / "runs.json"
    inputs = iter((str(run_id), str(output_path), "yes"))
    monkeypatch.setattr("builtins.input", lambda prompt: next(inputs))
    monkeypatch.setattr(main.os, "name", "nt")

    main.export_selected_runs()

    assert not output_path.exists()
    assert "Sensitive exports are disabled on Windows" in capsys.readouterr().out


def test_export_does_not_overwrite_existing_file(initialized_db, tmp_path):
    destination = tmp_path / "runs.json"
    destination.write_text("existing", encoding="utf-8")

    with pytest.raises(FileExistsError):
        main._write_export_file(str(destination), "replacement")

    assert destination.read_text(encoding="utf-8") == "existing"
    assert {path.name for path in tmp_path.iterdir()} == {"runs.db", "runs.json"}


def test_failed_export_cleans_up_temporary_file(tmp_path, monkeypatch):
    destination = tmp_path / "runs.json"

    def fail_link(*args, **kwargs):
        raise OSError("cannot publish")

    monkeypatch.setattr(main.os, "link", fail_link)
    with pytest.raises(OSError, match="cannot publish"):
        main._write_export_file(str(destination), "{}")

    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []


def test_history_and_inspection_report_database_path_errors(monkeypatch, capsys):
    monkeypatch.setattr(
        main, "list_tool_runs", Mock(side_effect=OSError("database path denied"))
    )
    monkeypatch.setattr(
        main, "get_tool_run", Mock(side_effect=OSError("database path denied"))
    )

    assert main.show_run_history() is None
    main.inspect_tool_run(1)

    assert capsys.readouterr().out.count("database path denied") == 2


def test_history_filter_reports_database_errors(monkeypatch, capsys):
    monkeypatch.setattr(
        main,
        "list_tool_runs",
        Mock(side_effect=sqlite3.OperationalError("database unavailable")),
    )
    choices = iter((1, 6))
    inputs = iter(("holehe", "success"))
    monkeypatch.setattr(main, "_choose_option", lambda options, title: next(choices))
    monkeypatch.setattr("builtins.input", lambda prompt: next(inputs))

    main.run_history_menu()

    assert capsys.readouterr().out.count(
        "Run history query failed: database unavailable"
    ) == 2


def test_idempotent_request_hash_uses_hmac_sha256(monkeypatch):
    secret = "s" * 32
    monkeypatch.setenv("OSINTBEAST_IDEMPOTENCY_SECRET", secret)

    actual = tool_runs.idempotent_request_hash("holehe", "person@example.com")
    request_data = json.dumps(
        ["holehe", "person@example.com"],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    expected = hmac.new(
        secret.encode("utf-8"), request_data, hashlib.sha256
    ).hexdigest()

    assert actual == expected
    assert len(actual) == 64


def test_idempotent_request_hash_changes_with_secret_and_request(monkeypatch):
    monkeypatch.setenv("OSINTBEAST_IDEMPOTENCY_SECRET", "a" * 32)
    first = tool_runs.idempotent_request_hash("holehe", "person@example.com")

    assert (
        tool_runs.idempotent_request_hash("holehe", "person@example.com") == first
    )

    monkeypatch.setenv("OSINTBEAST_IDEMPOTENCY_SECRET", "b" * 32)
    assert (
        tool_runs.idempotent_request_hash("holehe", "person@example.com") != first
    )
    assert tool_runs.idempotent_request_hash("holehe", "other@example.com") != (
        tool_runs.idempotent_request_hash("holehe", "person@example.com")
    )


@pytest.mark.parametrize("secret", [None, "too-short"])
def test_idempotent_request_hash_requires_a_configured_secret(monkeypatch, secret):
    if secret is None:
        monkeypatch.delenv("OSINTBEAST_IDEMPOTENCY_SECRET", raising=False)
    else:
        monkeypatch.setenv("OSINTBEAST_IDEMPOTENCY_SECRET", secret)

    with pytest.raises(RuntimeError, match="OSINTBEAST_IDEMPOTENCY_SECRET"):
        tool_runs.idempotent_request_hash("holehe", "person@example.com")
