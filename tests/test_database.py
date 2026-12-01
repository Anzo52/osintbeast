import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

import downloader
import holehe_integration
from data.utils import database, init_db


def test_setup_database_loads_both_idempotent_schemas(tmp_path, monkeypatch):
    db_path = tmp_path / "osintbeast_test.db"
    monkeypatch.setattr(database, "DB_FILE", str(db_path))

    database.setup_database()
    database.setup_database()

    with database.connect_db() as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {
            "Platforms", "Names", "Locations", "Domains", "Services",
            "Urls", "Usernames", "ToolCatalog", "ToolSources", "ToolResults",
            "ToolRuns",
        } <= tables
        assert conn.execute("PRAGMA foreign_keys").fetchone() == (1,)
        location_types = {
            row[1]: row[2] for row in conn.execute("PRAGMA table_info(Locations)")
        }
        assert location_types["addressNum"] == "TEXT"
        assert location_types["apt"] == "TEXT"
        assert location_types["zip"] == "TEXT"


def test_database_paths_resolve_to_source_checkout(monkeypatch):
    monkeypatch.delenv("OSINTBEAST_DB_PATH", raising=False)
    project_root = Path(__file__).resolve().parents[1]

    db_file, schema_dir, _, _ = database.setup_database_paths(database.__file__)

    assert db_file == str(project_root / "osintbeast.db")
    assert schema_dir == project_root / "data" / "schemas"


def test_installed_database_defaults_to_user_data_directory(
    monkeypatch, tmp_path
):
    monkeypatch.delenv("OSINTBEAST_DB_PATH", raising=False)
    if os.name == "nt":
        user_data_root = tmp_path / "AppData"
        monkeypatch.setenv("APPDATA", str(user_data_root))
        expected_root = user_data_root / "osintbeast"
    elif sys.platform == "darwin":
        home = tmp_path / "home"
        monkeypatch.setattr(Path, "home", lambda: home)
        expected_root = home / "Library" / "Application Support" / "osintbeast"
    else:
        user_data_root = tmp_path / "xdg-data"
        monkeypatch.setenv("XDG_DATA_HOME", str(user_data_root))
        expected_root = user_data_root / "osintbeast"

    installed_module = tmp_path / "site-packages" / "data" / "utils" / "database.py"
    installed_module.parent.mkdir(parents=True)
    schema_resources = tmp_path / "schema-resources"
    schema_resources.mkdir()
    monkeypatch.setattr(database, "files", lambda _: schema_resources)

    db_file, schema_dir, _, _ = database.setup_database_paths(installed_module)

    assert db_file == str(expected_root / "osintbeast.db")
    assert schema_dir == schema_resources


def test_mysql_schemas_are_split_by_domain_and_include_run_history():
    schema_dir = Path(__file__).resolve().parents[1] / "data" / "schemas"
    info_schema = (schema_dir / "mysql-infoschema.sql").read_text(encoding="utf-8")
    tool_schema = (schema_dir / "mysql-toolschema.sql").read_text(encoding="utf-8")

    assert "CREATE TABLE IF NOT EXISTS Platforms" in info_schema
    assert "CREATE TABLE IF NOT EXISTS Locations" in info_schema
    assert "CREATE TABLE IF NOT EXISTS ToolCatalog" not in info_schema
    assert "zip VARCHAR(16)" in info_schema
    assert "KEY idx_services_platform (platformID)" in info_schema
    assert "CREATE TABLE IF NOT EXISTS ToolCatalog" in tool_schema
    assert "CREATE TABLE IF NOT EXISTS ToolSources" in tool_schema
    assert "CREATE TABLE IF NOT EXISTS ToolResults" in tool_schema
    assert "CREATE TABLE IF NOT EXISTS ToolRuns" in tool_schema
    assert "CREATE TABLE IF NOT EXISTS Platforms" not in tool_schema
    assert "UNIQUE KEY uq_domains_domain (domain)" in info_schema
    assert "CONSTRAINT fk_usernames_services" in info_schema
    assert "KEY idx_toolresults_tool_created (toolName, createdAt)" in tool_schema
    assert (
        "CHECK (status IN ('running', 'success', 'failed', 'timed_out'))"
        in tool_schema
    )


def test_setup_database_preserves_existing_data_and_repairs_missing_objects(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "existing.db"))
    database.setup_database()
    database.insert_data("Platforms", {"platform": "existing"})
    with database.connect_db() as conn:
        conn.execute("DROP INDEX idx_usernames_name")
        conn.execute("DROP INDEX idx_services_platform")

    database.setup_database()

    assert database.query_database("SELECT platform FROM Platforms") == [("existing",)]
    assert database.query_database(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?",
        ("idx_usernames_name",),
    ) == [("idx_usernames_name",)]
    assert database.query_database(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?",
        ("idx_services_platform",),
    ) == [("idx_services_platform",)]


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO Platforms VALUES ('added')",
        "UPDATE Platforms SET platform = 'updated'",
        "DELETE FROM Platforms",
        "CREATE TABLE other (value TEXT)",
        "WITH target AS (SELECT 1) DELETE FROM Platforms",
    ],
)
def test_query_database_rejects_sqlite_writes(monkeypatch, statement):
    uri = "file:read_only_query_test?mode=memory&cache=shared"
    anchor = sqlite3.connect(uri, uri=True)
    try:
        anchor.execute("CREATE TABLE Platforms (platform TEXT)")
        anchor.execute("INSERT INTO Platforms VALUES ('original')")
        anchor.commit()
        storage = database.SQLiteStorage("", Path(), (), frozenset())
        monkeypatch.setattr(storage, "connect", lambda: sqlite3.connect(uri, uri=True))
        monkeypatch.setattr(database, "_get_storage", lambda: storage)

        assert database.query_database(
            "SELECT platform FROM Platforms WHERE platform = ?", ("original",)
        ) == [("original",)]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            database.query_database(statement)
        assert anchor.execute("SELECT platform FROM Platforms").fetchall() == [
            ("original",)
        ]
    finally:
        anchor.close()


def test_query_database_rejects_sqlite_attach(monkeypatch):
    uri = "file:read_only_attach_test?mode=memory&cache=shared"
    anchor = sqlite3.connect(uri, uri=True)
    try:
        anchor.execute("PRAGMA query_only = ON")
        anchor.execute("ATTACH DATABASE ':memory:' AS other")
        assert any(row[1] == "other" for row in anchor.execute("PRAGMA database_list"))

        storage = database.SQLiteStorage("", Path(), (), frozenset())
        monkeypatch.setattr(storage, "connect", lambda: sqlite3.connect(uri, uri=True))
        monkeypatch.setattr(database, "_get_storage", lambda: storage)
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            database.query_database("ATTACH DATABASE ':memory:' AS other")
    finally:
        anchor.close()


def test_query_database_rejects_state_changing_statements(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "query.db"))
    database.setup_database()
    database.insert_data("Platforms", {"platform": "before"})

    with pytest.raises(sqlite3.OperationalError):
        database.query_database(
            "UPDATE Platforms SET platform = ? WHERE platform = ?",
            ("after", "before"),
        )
    assert database.query_database("SELECT platform FROM Platforms") == [("before",)]


def test_setup_database_rolls_back_all_schemas_on_sql_error(tmp_path, monkeypatch):
    db_path = tmp_path / "broken.db"
    monkeypatch.setattr(database, "DB_FILE", str(db_path))
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE existing (value TEXT)")
        conn.execute("INSERT INTO existing VALUES ('preserved')")
    schema_dir = tmp_path / "schemas"
    schema_dir.mkdir()
    (schema_dir / "sqlite-infoschema.sql").write_text(
        "CREATE TABLE first_table (id INTEGER);", encoding="utf-8"
    )
    (schema_dir / "sqlite-toolschema.sql").write_text(
        "CREATE TABLE second_table (id INTEGER); INVALID SQL;", encoding="utf-8"
    )
    monkeypatch.setattr(database, "SCHEMA_DIR", schema_dir)

    with pytest.raises(sqlite3.OperationalError):
        database.setup_database()

    assert database.query_database(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ) == [("existing",)]
    assert database.query_database("SELECT value FROM existing") == [("preserved",)]


def test_missing_schema_does_not_create_database(tmp_path, monkeypatch):
    db_path = tmp_path / "missing.db"
    monkeypatch.setattr(database, "DB_FILE", str(db_path))
    monkeypatch.setattr(database, "SCHEMA_DIR", tmp_path)
    (tmp_path / "sqlite-infoschema.sql").write_text(
        "CREATE TABLE first_table (id INTEGER);", encoding="utf-8"
    )

    with pytest.raises(FileNotFoundError, match="sqlite-toolschema.sql"):
        database.setup_database()

    assert not db_path.exists()


def test_setup_database_is_independent_of_working_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "cwd.db"))
    monkeypatch.chdir(tmp_path)

    database.setup_database()

    assert database.query_database(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'ToolResults'"
    ) == [("ToolResults",)]


def test_legacy_downloader_initializes_full_schema(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "downloader.db"))
    downloader.setup_database()

    assert database.query_database(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'ToolResults'"
    ) == [("ToolResults",)]


def test_holehe_result_uses_initialized_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "results.db"))
    database.setup_database()
    holehe_integration.save_tool_result(
        "holehe",
        "person@example.com",
        "output for person@example.com and person@example.com.invalid",
    )

    assert database.query_database(
        "SELECT toolName, queryText, resultText FROM ToolResults"
    ) == [(
        "holehe",
        "person@example.com",
        "output for person@example.com and person@example.com.invalid",
    )]


def test_database_path_override_is_shared_across_modules(tmp_path):
    env = os.environ.copy()
    env["OSINTBEAST_DB_PATH"] = "custom.db"
    project_root = Path(database.__file__).resolve().parents[2]
    env["PYTHONPATH"] = os.pathsep.join(
        (str(project_root / "src"), str(project_root))
    )
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import data.utils.database as database; "
                "import downloader, holehe_integration; "
                "database.setup_database(); "
                "assert database.DB_FILE == downloader.DB_FILE; "
                "holehe_integration.save_tool_result('holehe', 'test', 'result'); "
                "assert database.list_tool_results()[0][3] == 'result'"
            ),
        ],
        cwd=tmp_path,
        env=env,
        check=True,
    )
    assert (tmp_path / "custom.db").is_file()


def test_initialization_failure_propagates(monkeypatch):
    def fail():
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(init_db, "setup_database", fail)
    with pytest.raises(sqlite3.OperationalError, match="unable to open database file"):
        init_db.init_db()



def test_insert_query_and_save_tool_result(tmp_path, monkeypatch):
    db_path = tmp_path / "osintbeast_results.db"
    monkeypatch.setattr(database, "DB_FILE", str(db_path))
    database.setup_database()

    database.insert_data("Platforms", {"platform": "example-social"})
    assert database.query_database(
        "SELECT platform FROM Platforms WHERE platform = ?", ("example-social",)
    ) == [("example-social",)]

    result_id = database.save_tool_result("holehe", "person@example.com", "output")
    results = database.list_tool_results()
    assert results[0] == (
        result_id, "holehe", "person@example.com", "output", results[0][4]
    )


@pytest.mark.parametrize(
    "query",
    [
        "INSERT INTO Platforms (platform) VALUES ('new')",
        "UPDATE Platforms SET platform = 'changed'",
        "DELETE FROM Platforms",
        "WITH target AS (SELECT 1) DELETE FROM Platforms RETURNING platform",
        "DROP TABLE Platforms",
    ],
)
def test_query_database_rejects_state_changes(tmp_path, monkeypatch, query):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "query-readonly.db"))
    database.setup_database()
    database.insert_data("Platforms", {"platform": "preserved"})

    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        database.query_database(query)

    assert database.query_database(
        "SELECT platform FROM Platforms"
    ) == [("preserved",)]


def test_sqlite_connections_have_a_bounded_lock_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "timeout.db"))
    with database.connect_db() as conn:
        assert conn.execute("PRAGMA busy_timeout").fetchone() == (5000,)


def test_list_tool_results_orders_newest_first_and_enforces_limit(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "results.db"))
    database.setup_database()
    for query_text in ("oldest", "middle", "newest"):
        database.save_tool_result("holehe", query_text, query_text)

    assert [row[2] for row in database.list_tool_results(limit=2)] == [
        "newest", "middle"
    ]
    assert [row[2] for row in database.list_tool_results(limit=1)] == ["newest"]
    for limit in (0, 501):
        with pytest.raises(ValueError, match="between 1 and 500"):
            database.list_tool_results(limit=limit)


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (None, None),
        ("123456789012345", "123456789012345"),
        ("12345678901234567", "12345678901234567"),
        ("123456789012345678", "1234… [truncated]"),
        ("x" * 1000000, "xxxx… [truncated]"),
    ],
)
def test_saved_results_preserve_targets_and_remain_bounded(
    tmp_path, monkeypatch, result, expected
):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "capped-results.db"))
    database.setup_database()
    database.save_tool_result("holehe", "private@example.com", result)

    row = database.list_tool_results(
        max_result_text_chars=17
    )[0]
    assert row[2:4] == ("private@example.com", expected)


def test_saved_results_remain_bounded_and_show_targets(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "capped-redaction.db"))
    database.setup_database()
    database.save_tool_result("maigret", "alice", "alice alice alice")

    row = database.list_tool_results(max_result_text_chars=17)[0]
    assert row[3] == "alice alice alice"


def test_truncated_saved_results_preserve_successful_findings(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "overlap.db"))
    database.setup_database()
    database.save_tool_result("holehe", "a a", "a " * 30)
    assert database.list_tool_results(
        1, max_result_text_chars=15
    )[0][3] == "a … [truncated]"


def test_truncation_preserves_successful_target_identifiers(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "overlapping-chain.db"))
    database.setup_database()
    query = "secret secret"
    result = (query + " | ") * 5 + "xsecret secret secret secret!"
    database.save_tool_result("holehe", query, result)

    preview = database.list_tool_results(
        1, max_result_text_chars=108
    )[0][3]

    assert "secret" in preview
    assert preview.startswith("secret secret | ")
    assert preview.endswith("… [truncated]")
    assert len(preview) <= 108


def test_list_tool_runs_filters_and_uses_stable_cursor_pagination(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "runs.db"))
    database.setup_database()
    run_ids = []
    for tool, status in (
        ("holehe", "success"),
        ("maigret", "failed"),
        ("holehe", "success"),
        ("sherlock", "timed_out"),
    ):
        run_id = database.start_tool_run(tool, "input")
        if status == "success":
            database.finish_tool_run(run_id, status, result_text="result")
        else:
            database.finish_tool_run(run_id, status, error_text="error")
        run_ids.append(run_id)

    first_page = database.list_tool_runs(limit=2)
    assert [row[0] for row in first_page] == run_ids[3:1:-1]

    database.start_tool_run("newer", "inserted between pages")
    next_page = database.list_tool_runs(
        limit=2, before_run_id=first_page[-1][0]
    )
    assert [row[0] for row in next_page] == run_ids[1::-1]
    assert database.list_tool_runs(
        tool_name="holehe", status="success"
    )[0][0] == run_ids[2]
    assert database.list_tool_runs(
        tool_name="holehe' OR 1=1 --"
    ) == []


def test_background_run_status_filters_and_exports_use_execution_state(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "run-states.db"))
    database.setup_database()
    now = int(time.time() * 1000)
    owner = "a" * 32

    cancelled, _, _ = database.create_background_run(
        "maigret", "cancelled", owner_token=owner,
        lease_expires_at=now + 60_000,
    )
    assert database.cancel_background_run(cancelled)
    assert [row[0] for row in database.list_tool_runs(status="failed")] == [
        cancelled
    ]
    assert database.list_tool_runs(status="cancelled") == []

    queued, _, _ = database.create_background_run(
        "maigret", "queued", owner_token="b" * 32,
        lease_expires_at=now - 1,
    )
    assert database.recover_expired_background_run(
        queued, "b" * 32, 1, now, True
    )
    indeterminate, _, _ = database.create_background_run(
        "maigret", "indeterminate", owner_token="c" * 32,
        lease_expires_at=now - 1,
    )
    assert database.recover_expired_background_run(
        indeterminate, "c" * 32, 1, now, False
    )

    exported = {
        row["run_id"]: row
        for row in json.loads(
            database.export_tool_runs_json([queued, indeterminate])
        )
    }
    assert exported[queued]["status"] == "queued"
    assert exported[indeterminate]["status"] == "indeterminate"


def test_insert_rejects_unknown_table_and_column(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "safe.db"))
    database.setup_database()

    with pytest.raises(ValueError):
        database.insert_data("NotATable", {"value": "x"})
    with pytest.raises(ValueError):
        database.insert_data("Platforms", {"missing_column": "x"})


def test_insert_binds_values_and_rejects_identifier_injection(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "injection.db"))
    database.setup_database()

    # A value containing SQL syntax remains ordinary data.
    payload = "safe'); DROP TABLE Platforms; --"
    database.insert_data("Platforms", {"platform": payload})
    assert database.query_database(
        "SELECT platform FROM Platforms WHERE platform = ?", (payload,)
    ) == [(payload,)]

    with pytest.raises(ValueError):
        database.insert_data('Platforms"; DROP TABLE Platforms; --', {"platform": "x"})
    with pytest.raises(ValueError):
        database.insert_data("Platforms", {'platform" ) VALUES ("x"); --': "x"})

    assert database.query_database(
        "SELECT platform FROM Platforms WHERE platform = ?", (payload,)
    ) == [(payload,)]


def test_insert_data_preserves_foreign_key_enforcement(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "foreign-key.db"))
    database.setup_database()

    with pytest.raises(IntegrityError):
        database.insert_data(
            "Services", {"serviceName": "orphan", "platformID": 999}
        )


def test_reconcile_stale_tool_runs_preserves_recent_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "reconcile.db"))
    database.setup_database()
    stale_id = database.start_tool_run("maigret", "stale")
    recent_id = database.start_tool_run("maigret", "recent")
    with database.connect_db() as conn:
        conn.execute(
            "UPDATE ToolRuns SET startedAt = datetime('now', '-11 minutes') "
            "WHERE runID = ?",
            (stale_id,),
        )

    assert database.reconcile_stale_tool_runs() == 1
    assert database.get_tool_run(stale_id)[3:6] == (
        "failed", None, "Run outcome could not be persisted."
    )
    assert database.get_tool_run(stale_id)[7] is not None
    assert database.get_tool_run(recent_id)[3] == "running"


@pytest.mark.parametrize("age", [0, -1, True, 1.5])
def test_reconcile_stale_tool_runs_rejects_invalid_age(age):
    with pytest.raises(ValueError, match="positive integer"):
        database.reconcile_stale_tool_runs(age)


def test_run_history_cursor_pagination_is_stable(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "history.db"))
    database.setup_database()
    first = database.start_tool_run("holehe", "one")
    second = database.start_tool_run("holehe", "two")
    third = database.start_tool_run("sherlock", "three")

    assert [row[0] for row in database.list_tool_runs(limit=1)] == [third]
    assert [row[0] for row in database.list_tool_runs(limit=1, cursor=third)] == [second]
    assert [row[0] for row in database.list_tool_runs(limit=1, cursor=second)] == [first]
    assert [row[0] for row in database.list_tool_runs(tool_name="holehe")] == [second, first]


def test_run_ids_reject_sqlite_overflow(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "ids.db"))
    database.setup_database()
    oversized = 1 << 63
    with pytest.raises(ValueError, match="positive SQLite integer"):
        database.get_tool_run(oversized)
    with pytest.raises(ValueError, match="positive SQLite integers"):
        database.export_tool_runs_json([oversized])


def test_get_tool_result_includes_original_input(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "saved-result.db"))
    database.setup_database()
    result_id = database.save_tool_result(
        "holehe", "person@example.com", '[{"name": "Example", "exists": true}]'
    )

    result = database.get_tool_result(result_id)

    assert result["input"] == "person@example.com"
    assert result["result"] == '[{"name": "Example", "exists": true}]'
