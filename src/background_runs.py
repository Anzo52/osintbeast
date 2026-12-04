"""Bounded, process-isolated execution for use by a web application."""

import hashlib
import hmac
import json
import logging
import math
import multiprocessing
import multiprocessing.connection
import os
import re
import secrets
import signal
import stat
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from data.utils import database
from helix_integration import run_helix
from helix_integration import validate_username as validate_helix
from holehe_integration import run_holehe, validate_email
from maigret_integration import run_maigret
from maigret_integration import validate_username as validate_maigret
from sherlock_integration import run_sherlock
from sherlock_integration import validate_username as validate_sherlock
from tool_runs import discard_isolated_process_output

_LOG = logging.getLogger(__name__)
_SHUTDOWN_TIMEOUT_SECONDS = 5
_LEASE_GRACE_SECONDS = 30
_LEASE_RENEW_INTERVAL_SECONDS = 5
_SPOOL_FILENAME = re.compile(r"run-([1-9][0-9]*)-([1-9][0-9]*)-([0-9a-f]{32})\.json\Z")
_WALL_TIME = time.time
_TOOLS = {
    "holehe": (validate_email, run_holehe),
    "maigret": (validate_maigret, run_maigret),
    "helix": (validate_helix, run_helix),
    "sherlock": (validate_sherlock, run_sherlock),
}


class CapacityError(RuntimeError):
    """The configured number of active runs has been reached."""


class StartupPersistenceError(RuntimeError):
    """A startup failure could not be recorded; run_id can be used to retry."""

    def __init__(self, run_id, startup_error=None, persistence_error=None):
        message = "Could not persist background run startup failure."
        if startup_error is not None:
            message += f" {startup_error}"
        if persistence_error is not None:
            message += f" Persistence also failed: {persistence_error}"
        super().__init__(message)
        self.run_id = run_id


class IdempotencyConflict(RuntimeError):
    """An idempotency key was reused for a different submission."""


@dataclass(frozen=True)
class RunLimits:
    max_concurrent: int = 2
    timeout_seconds: float = 300
    max_query_chars: int = 254
    max_output_bytes: int = 1_000_000

    def __post_init__(self):
        for value in (self.max_concurrent, self.max_query_chars, self.max_output_bytes):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError("Run limits must be positive integers.")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be finite and positive.")


def _watch_parent(parent_sentinel, deadline, timed_out):
    remaining = max(0, deadline - time.monotonic())
    if not multiprocessing.connection.wait([parent_sentinel], timeout=remaining):
        timed_out.set()
    if os.name == "posix":
        os.killpg(os.getpgrp(), signal.SIGKILL)
    else:
        os._exit(1)


def _write_spooled_outcome(spool_dir, run_id, attempt, owner_token, status, value):
    if (
        not isinstance(run_id, int) or isinstance(run_id, bool)
        or not 1 <= run_id <= database.SQLITE_MAX_INTEGER
        or not isinstance(attempt, int) or isinstance(attempt, bool)
        or not 1 <= attempt <= (1 << 31) - 1
        or not isinstance(owner_token, str)
        or not re.fullmatch(r"[0-9a-f]{32}", owner_token)
        or not isinstance(status, str)
        or status not in {"success", "failed", "timed_out", "indeterminate"}
        or not isinstance(value, str)
    ):
        raise ValueError("Invalid background outcome spool record.")
    directory = Path(spool_dir)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise OSError("Background outcome spool must be a real directory.")
    directory.chmod(0o700)
    filename = f"run-{run_id}-{attempt}-{owner_token}.json"
    destination = directory / filename
    descriptor, temporary = tempfile.mkstemp(prefix=".outcome-", dir=directory)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(
                {"run_id": run_id, "attempt": attempt, "owner_token": owner_token,
                 "status": status, "value": value},
                stream,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        if hasattr(os, "O_DIRECTORY"):
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return destination


def _worker(
    connection, tool_name, query, max_output_bytes, deadline=None,
    timed_out=None, spool_context=None, spool_error_fd=None, run_options=None,
):
    status, message = b"F", "Background worker failed."
    try:
        if os.name == "posix":
            os.setsid()
        if deadline is not None:
            if timed_out is None:
                timed_out = threading.Event()
            parent = multiprocessing.parent_process()
            if parent is None:
                raise RuntimeError("Background worker has no parent process.")
            threading.Thread(
                target=_watch_parent,
                args=(parent.sentinel, deadline, timed_out),
                daemon=True,
            ).start()
        if tool_name == "holehe":
            output = _TOOLS[tool_name][1](query)["output"]
        elif tool_name == "helix":
            output = _TOOLS[tool_name][1](query, options=run_options)
        else:
            output = _TOOLS[tool_name][1](query)
        if not isinstance(output, str):
            raise ValueError("Tool returned an invalid result.")
        # Successful OSINT results must retain the target identifier.
        payload = output.encode("utf-8")
        if len(payload) > max_output_bytes:
            raise ValueError("Tool output exceeded the configured limit.")
        status, message = b"S", output
    except BaseException as exc:
        status = b"T" if isinstance(exc, TimeoutError) else b"F"
        if isinstance(exc, (TimeoutError, RuntimeError, OSError, ImportError, ValueError)):
            message = str(exc) or f"Worker failed ({type(exc).__name__})."
        else:
            message = f"{tool_name} failed unexpectedly ({type(exc).__name__})."
        message = message.encode("utf-8")[:max_output_bytes].decode(
            "utf-8", errors="ignore"
        )
    if deadline is not None and (
        timed_out is not None and timed_out.is_set()
        or time.monotonic() >= deadline
    ):
        status = b"T"
        message = "Background run exceeded its time limit."
    if spool_context is not None:
        try:
            _write_spooled_outcome(*spool_context, {
                b"S": "success", b"F": "failed", b"T": "timed_out"
            }[status], message)
        except Exception:
            if spool_error_fd is None:
                _LOG.exception("Could not durably spool background run outcome")
            else:
                try:
                    os.write(spool_error_fd, b"Could not durably spool background run outcome\n")
                except OSError:
                    _LOG.exception("Could not report background run spool failure")
    try:
        connection.send_bytes(
            status + message.encode("utf-8")[:max_output_bytes]
        )
    except (BrokenPipeError, OSError):
        pass
    finally:
        connection.close()


def _worker_entrypoint(worker, connection, tool_name, *args, run_options=None):
    worker_options = {"run_options": run_options} if tool_name == "helix" else {}
    if tool_name == "holehe":
        error_fd = os.dup(2)
        try:
            discard_isolated_process_output()
            if worker is _worker:
                worker(connection, tool_name, *args, spool_error_fd=error_fd, **worker_options)
            else:
                worker(connection, tool_name, *args, **worker_options)
        finally:
            os.close(error_fd)
    else:
        worker(connection, tool_name, *args, **worker_options)


def _stop_process(process):
    if process.pid is None:
        return
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.is_alive():
        process.kill()
    process.join()


def _now_ms():
    return int(_WALL_TIME() * 1000)


def _unique_json_object(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"Duplicate key in background outcome spool: {key}")
        record[key] = value
    return record


class BackgroundRuns:
    """A per-process service backed by durable run state and outcome files."""

    def __init__(self, limits: RunLimits = RunLimits()):
        self.limits = limits
        self._context = multiprocessing.get_context("spawn")
        self._lock = threading.Lock()
        self._idempotency_lock = threading.Lock()
        self._jobs = {}
        self._launching = set()
        self._reservations = set()
        self._spool_dir = Path(
            os.environ.get(
                "OSINTBEAST_RUN_SPOOL_DIR",
                str(Path(database.DB_FILE).resolve().parent / "osintbeast-run-spool"),
            )
        ).expanduser().absolute()
        self._spool_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self._spool_dir.is_symlink() or not self._spool_dir.is_dir():
            raise OSError("Background outcome spool must be a real directory.")
        self._spool_dir.chmod(0o700)
        if os.name == "posix" and stat.S_IMODE(self._spool_dir.stat().st_mode) != 0o700:
            raise OSError("Could not restrict background outcome spool permissions.")
        self._retry_wakeup = threading.Event()
        self._retry_stop = threading.Event()
        self._retry_thread = None
        self._closed = False
        self._recover()
        self._schedule_retry()


    def _options_path(self, run_id):
        return self._spool_dir / f"options-{run_id}.json"

    def _write_run_options(self, run_id, options):
        if options is None:
            return
        destination = self._options_path(run_id)
        descriptor, temporary = tempfile.mkstemp(prefix=".options-", dir=self._spool_dir)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                descriptor = None
                json.dump(options, stream, ensure_ascii=False, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _load_run_options(self, run_id):
        path = self._options_path(run_id)
        try:
            if path.is_symlink() or not path.is_file():
                return None
            if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) != 0o600:
                raise OSError("Background run options file permissions are not restricted.")
            with path.open("r", encoding="utf-8") as stream:
                value = json.load(stream)
        except FileNotFoundError:
            return None
        if not isinstance(value, dict):
            raise ValueError("Stored background run options are invalid.")
        return value

    def submit(
        self, tool_name: str, query: str, idempotency_key: str | None = None,
        options: dict | None = None,
    ) -> int:
        if idempotency_key is None:
            return self._submit(tool_name, query, idempotency_key, options)
        with self._idempotency_lock:
            return self._submit(tool_name, query, idempotency_key, options)

    def _submit(
        self, tool_name: str, query: str, idempotency_key: str | None = None,
        options: dict | None = None,
    ) -> int:
        if not isinstance(tool_name, str) or tool_name not in _TOOLS:
            raise ValueError("Unsupported tool.")
        if not isinstance(query, str) or len(query) > self.limits.max_query_chars:
            raise ValueError("Query exceeds the configured limit.")
        if idempotency_key is not None and (
            not isinstance(idempotency_key, str)
            or not 1 <= len(idempotency_key) <= 128
            or any(not 33 <= ord(char) <= 126 for char in idempotency_key)
        ):
            raise ValueError(
                "Idempotency-Key must contain 1 to 128 visible ASCII characters."
            )
        query = _TOOLS[tool_name][0](query)
        if tool_name == "helix":
            from helix_integration import validate_options
            options = validate_options(options)
        elif options not in (None, {}):
            raise ValueError(f"{tool_name} does not accept run options.")
        key_hash = fingerprint = None
        if idempotency_key is not None:
            key_bytes = idempotency_key.encode("ascii")
            key_hash = hashlib.sha256(key_bytes).hexdigest()
            request_components = [tool_name, query]
            if options:
                request_components.append(options)
            request_hash = hmac.new(
                key_bytes,
                json.dumps(
                    request_components, ensure_ascii=False, separators=(",", ":")
                ).encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            fingerprint = request_hash
            existing = database.get_background_run_by_key(key_hash)
            if existing is not None:
                matches_request = existing[1:] == (tool_name, fingerprint)
                if not matches_request and tool_name == "helix" and options == validate_options():
                    legacy_hash = hmac.new(
                        key_bytes,
                        json.dumps(
                            [tool_name, query], ensure_ascii=False, separators=(",", ":")
                        ).encode("utf-8"),
                        hashlib.sha256,
                    ).hexdigest()
                    matches_request = existing[1:] == (tool_name, legacy_hash)
                if not matches_request:
                    raise IdempotencyConflict(
                        "Idempotency-Key was already used for a different run."
                    )
                self._recover_run(existing[0], query=query, options=options)
                return existing[0]

        with self._lock:
            if self._closed:
                raise RuntimeError("Background run service is closed.")
            if self._active_count() >= self.limits.max_concurrent:
                raise CapacityError("Background run capacity reached.")
            reservation = object()
            self._reservations.add(reservation)
        try:
            owner_token = secrets.token_hex(16)
            lease_expires_at = _now_ms() + int(
                (self.limits.timeout_seconds + _LEASE_GRACE_SECONDS) * 1000
            )
            try:
                run_id, created, attempt = database.create_background_run(
                    tool_name,
                    query,
                    key_hash,
                    fingerprint,
                    owner_token,
                    lease_expires_at,
                )
            except database.IdempotencyConflictError as exc:
                raise IdempotencyConflict(str(exc)) from exc
            if not created:
                self._recover_run(run_id, query=query)
                return run_id
            self._write_run_options(run_id, options)
            self._launch(
                run_id, tool_name, query, reservation=reservation,
                owner_token=owner_token, attempt=attempt,
                lease_expires_at=lease_expires_at, options=options,
            )
            return run_id
        finally:
            with self._lock:
                self._reservations.discard(reservation)

    def _active_count(self):
        active_jobs = sum(not job[2].is_set() for job in self._jobs.values())
        return active_jobs + len(self._launching) + len(self._reservations)

    def _mark_outcome_detected(self, event):
        with self._lock:
            event.set()

    def _launch(
        self, run_id, tool_name, query, *, reservation=None, owner_token=None,
        attempt=None, lease_expires_at=None, options=None,
    ):
        with self._lock:
            if self._closed or run_id in self._jobs or run_id in self._launching:
                return False
            if reservation is None and self._active_count() >= self.limits.max_concurrent:
                return False
            self._launching.add(run_id)
            if reservation is not None:
                self._reservations.discard(reservation)
        try:
            if attempt is None:
                owner_token = secrets.token_hex(16)
                lease_expires_at = _now_ms() + int(
                    (self.limits.timeout_seconds + _LEASE_GRACE_SECONDS) * 1000
                )
                attempt = database.claim_background_run(
                    run_id, owner_token, lease_expires_at
                )
                if attempt is None:
                    return False
            cancel = threading.Event()
            completed = threading.Event()
            outcome_detected = threading.Event()
            try:
                thread = threading.Thread(
                    target=self._supervise,
                    args=(run_id, tool_name, query, cancel, completed, owner_token,
                          attempt, lease_expires_at, outcome_detected, options),
                    name=f"tool-run-{run_id}",
                    daemon=True,
                )
                with self._lock:
                    closed = self._closed
                    if not closed:
                        self._jobs[run_id] = (
                            cancel, thread, completed, owner_token, attempt,
                            outcome_detected,
                        )
                        self._launching.discard(run_id)
                if closed:
                    database.cancel_background_run(run_id)
                    return False
                thread.start()
            except BaseException as startup_error:
                with self._lock:
                    self._jobs.pop(run_id, None)
                self._record_startup_failure(
                    run_id, owner_token, attempt, startup_error
                )
            return True
        except Exception:
            self._schedule_retry()
            raise
        finally:
            with self._lock:
                self._launching.discard(run_id)

    def _record_startup_failure(self, run_id, owner_token, attempt, startup_error):
        status, value = "failed", "Could not start background worker."
        try:
            path = _write_spooled_outcome(
                self._spool_dir, run_id, attempt, owner_token, status, value
            )
            persisted = database.finish_background_run(
                run_id, owner_token, attempt, status, error_text=value
            )
            if persisted:
                self._persist_spool_file(path)
            else:
                self._schedule_retry()
        except Exception as persistence_error:
            _LOG.exception("Could not persist background run startup failure")
            self._schedule_retry()
            if isinstance(startup_error, Exception):
                raise StartupPersistenceError(
                    run_id, startup_error, persistence_error
                ) from startup_error
        if isinstance(startup_error, BaseException) and not isinstance(
            startup_error, Exception
        ):
            try:
                startup_error.run_id = run_id
            except (AttributeError, TypeError):
                pass
        raise startup_error

    def _schedule_retry(self):
        thread = None
        with self._lock:
            self._retry_wakeup.set()
            if self._closed:
                return
            if self._retry_thread is not None and self._retry_thread.is_alive():
                return
            try:
                thread = threading.Thread(
                    target=self._retry_pending,
                    name="tool-run-persistence-retry",
                    daemon=True,
                )
                self._retry_thread = thread
            except Exception:
                self._retry_thread = None
                _LOG.exception("Could not start background recovery worker")
        if thread is None:
            try:
                self._process_spooled_outcomes()
            except Exception:
                _LOG.exception("Could not retry background outcomes inline")
            return
        try:
            thread.start()
        except Exception:
            with self._lock:
                if self._retry_thread is thread:
                    self._retry_thread = None
                self._retry_wakeup.set()
            _LOG.exception("Could not start background recovery worker")
            try:
                self._process_spooled_outcomes()
            except Exception:
                _LOG.exception("Could not retry background outcomes inline")

    def _read_spool(self, path):
        match = _SPOOL_FILENAME.fullmatch(path.name)
        if match is None:
            raise ValueError(f"Invalid background outcome filename: {path.name}")
        filename_run_id, filename_attempt = int(match[1]), int(match[2])
        filename_owner = match[3]
        directory_fd = os.open(
            self._spool_dir,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        try:
            descriptor = os.open(
                path.name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=directory_fd,
            )
            try:
                details = os.fstat(descriptor)
                path_details = os.stat(
                    path.name, dir_fd=directory_fd, follow_symlinks=False
                )
                if not stat.S_ISREG(details.st_mode):
                    raise ValueError("Background outcome spool entry is not a regular file.")
                if (
                    not stat.S_ISREG(path_details.st_mode)
                    or (details.st_dev, details.st_ino)
                    != (path_details.st_dev, path_details.st_ino)
                ):
                    raise ValueError("Background outcome spool entry changed while opening.")
                if os.name == "posix" and stat.S_IMODE(details.st_mode) & 0o077:
                    raise ValueError("Background outcome spool file permissions are too broad.")
                if details.st_size > self.limits.max_output_bytes * 6 + 4096:
                    raise ValueError("Background outcome spool file is too large.")
                with os.fdopen(descriptor, "r", encoding="utf-8") as stream:
                    descriptor = -1
                    record = json.load(stream, object_pairs_hook=_unique_json_object)
                    identity = (details.st_dev, details.st_ino)
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
        finally:
            os.close(directory_fd)
        if (
            not isinstance(record, dict)
            or set(record) != {"run_id", "attempt", "owner_token", "status", "value"}
            or isinstance(record.get("run_id"), bool)
            or not isinstance(record.get("run_id"), int)
            or isinstance(record.get("attempt"), bool)
            or not isinstance(record.get("attempt"), int)
            or not isinstance(record.get("owner_token"), str)
            or not re.fullmatch(r"[0-9a-f]{32}", record["owner_token"])
            or not isinstance(record.get("value"), str)
            or not isinstance(record.get("status"), str)
            or record["status"] not in {
                "success", "failed", "timed_out", "indeterminate",
            }
            or not 1 <= record["run_id"] <= database.SQLITE_MAX_INTEGER
            or not 1 <= record["attempt"] <= (1 << 31) - 1
            or len(record["value"].encode("utf-8")) > self.limits.max_output_bytes
            or (
                record["run_id"],
                record["attempt"],
                record["owner_token"],
            ) != (filename_run_id, filename_attempt, filename_owner)
        ):
            raise ValueError("Invalid or mismatched background outcome spool record.")
        return record, identity

    def _persist_spool_file(self, path):
        try:
            record, identity = self._read_spool(path)
        except FileNotFoundError:
            return True
        disposition = self._spool_outcome_disposition(record)
        if disposition == "obsolete":
            return self._remove_obsolete_spool_file(path, record, identity)
        if disposition != "replayable":
            return False
        persisted = database.finish_background_run(
            record["run_id"],
            record["owner_token"],
            record["attempt"],
            record["status"],
            result_text=record["value"] if record["status"] == "success" else None,
            error_text=record["value"] if record["status"] != "success" else None,
        )
        if not persisted:
            disposition = self._spool_outcome_disposition(record)
            if disposition == "obsolete":
                return self._remove_obsolete_spool_file(path, record, identity)
            if disposition != "replayable":
                return False
            state = database.get_background_run_state(record["run_id"])
            if state is None or state[0] not in {
                "success", "failed", "timed_out", "cancelled", "indeterminate",
            }:
                return False
            row = database.get_tool_run(record["run_id"])
            if state[0] == "cancelled":
                if (
                    state[1] != record["attempt"] or row is None
                    or row[3:6] != ("failed", None, "Run cancelled.")
                ):
                    return False
            elif state[1] != record["attempt"] or row is None or (
                state[0],
                row[4] if state[0] == "success" else row[5],
            ) != (record["status"], record["value"]):
                return False
        self._unlink_spool_file(path, identity)
        return True

    def _unlink_spool_file(self, path, identity):
        directory_fd = os.open(
            self._spool_dir,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        try:
            try:
                current = os.stat(path.name, dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                return True
            if not stat.S_ISREG(current.st_mode):
                raise ValueError("Refusing to delete a non-regular spool entry.")
            if (current.st_dev, current.st_ino) != identity:
                raise ValueError("Refusing to delete a replaced spool outcome.")
            os.unlink(path.name, dir_fd=directory_fd)
        finally:
            os.close(directory_fd)

    def _remove_obsolete_spool_file(self, path, record, identity):
        try:
            current_record, current_identity = self._read_spool(path)
        except FileNotFoundError:
            return True
        if current_identity != identity or current_record != record:
            return False
        if self._spool_outcome_disposition(current_record) != "obsolete":
            return False
        self._unlink_spool_file(path, identity)
        return True

    def _process_spooled_outcomes(self, run_id=None):
        paths = sorted(self._spool_dir.glob("run-*.json"))
        persistence_error = None
        for path in paths:
            if run_id is not None and not path.name.startswith(f"run-{run_id}-"):
                continue
            try:
                self._persist_spool_file(path)
            except FileNotFoundError:
                continue
            except ValueError:
                _LOG.warning(
                    "Rejected invalid background outcome spool %s", path.name,
                    exc_info=True,
                )
            except Exception as exc:
                _LOG.warning(
                    "Could not retry persistence for background outcome %s", path.name,
                    exc_info=True,
                )
                persistence_error = persistence_error or exc
        return persistence_error is not None

    def _spool_outcome_disposition(self, record):
        state = database.get_background_run_state(record["run_id"])
        if state is None:
            return "unknown"
        if state[1] > record["attempt"]:
            return "obsolete"
        if state[1] != record["attempt"]:
            return "unknown"
        if state[0] == "running":
            return (
                "replayable"
                if state[2] == record["owner_token"]
                else "unknown"
            )
        if state[0] not in {
            "success", "failed", "timed_out", "cancelled", "indeterminate",
        }:
            return "unknown"
        row = database.get_tool_run(record["run_id"])
        if row is None:
            return "unknown"
        if state[0] == "cancelled":
            return (
                "replayable"
                if row[3:6] == ("failed", None, "Run cancelled.")
                else "unknown"
            )
        return "replayable" if (
            state[0],
            row[4] if state[0] == "success" else row[5],
        ) == (record["status"], record["value"]) else "unknown"

    def _spool_outcome_is_replayable(self, record):
        return self._spool_outcome_disposition(record) == "replayable"

    def _has_retryable_spooled_outcomes(self):
        for path in self._spool_dir.glob("run-*.json"):
            try:
                record, _ = self._read_spool(path)
                if self._spool_outcome_is_replayable(record):
                    return True
            except FileNotFoundError:
                continue
            except ValueError:
                continue
        return False

    def _has_pending_outcome(self, run_id, state):
        if state is None or state[0] != "running":
            return False
        for path in self._spool_dir.glob(f"run-{run_id}-*.json"):
            try:
                record, _ = self._read_spool(path)
            except (OSError, ValueError):
                continue
            if (
                record["attempt"] == state[1]
                and record["owner_token"] == state[2]
            ):
                return True
        return False

    def _recover_run(self, run_id, *, query=None, options=None, fail_on_pending=False):
        self._process_spooled_outcomes(run_id)
        state = database.get_background_run_state(run_id)
        if state is None:
            database.recover_legacy_background_run(run_id, _now_ms())
            return
        if fail_on_pending and self._has_pending_outcome(run_id, state):
            raise RuntimeError("A durable background outcome is awaiting persistence.")
        if state[0] == "queued":
            row = database.get_tool_run(run_id)
            if row is not None and query is not None:
                self._launch(
                    run_id, row[1], query,
                    options=options if options is not None else self._load_run_options(run_id),
                )
        elif (
            state[0] == "running" and state[3] is not None
            and state[3] <= _now_ms()
        ):
            self._recover_expired_run(run_id, state)

    def _recover_expired_run(self, run_id, state):
        if self._process_spooled_outcomes(run_id):
            return
        current = database.get_background_run_state(run_id)
        if current is None or current[0] != "running":
            return
        if self._has_pending_outcome(run_id, current):
            return
        if current[3] is not None and current[3] <= _now_ms():
            row = database.get_tool_run(run_id)
            if row is None:
                return
            can_retry = row[1] != "holehe"
            changed = database.recover_expired_background_run(
                run_id, current[2], current[1], _now_ms(), can_retry
            )
            if changed and can_retry:
                if not self._launch(
                    run_id, row[1], row[2], options=self._load_run_options(run_id)
                ):
                    self._schedule_retry()

    def _recover(self):
        self._process_spooled_outcomes()
        for row in database.list_background_runs_for_recovery():
            run_id, state, attempt, owner_token, _lease, tool_name, query = row
            if state == "legacy":
                database.recover_legacy_background_run(run_id, _now_ms())
            elif state == "queued":
                if not self._launch(
                    run_id, tool_name, query, options=self._load_run_options(run_id)
                ):
                    self._schedule_retry()
            else:
                self._recover_expired_run(
                    run_id, (state, attempt, owner_token, _lease)
                )

    def status(self, run_id: int):
        try:
            self._recover_run(run_id, fail_on_pending=True)
            row = database.get_tool_run(run_id)
        except Exception as exc:
            raise RuntimeError("Could not persist background run outcome.") from exc
        if row is None:
            return None
        return dict(zip(
            ("runID", "toolName", "queryText", "status", "resultText", "errorText",
             "startedAt", "finishedAt"),
            row,
        ))

    def cancel(self, run_id: int) -> bool:
        if self._process_spooled_outcomes(run_id):
            return False
        with self._lock:
            job = self._jobs.get(run_id)
            if job is not None and (
                job[2].is_set() or job[5].is_set()
            ):
                return False
            if not database.cancel_background_run(run_id):
                return False
            if job is not None:
                job[0].set()
        return True

    def close(self):
        deadline = time.monotonic() + _SHUTDOWN_TIMEOUT_SECONDS
        with self._lock:
            self._closed = True
            jobs = list(self._jobs.items())
        for run_id, job in jobs:
            try:
                with self._lock:
                    cancelled = (
                        not job[2].is_set() and not job[5].is_set()
                        and database.cancel_background_run(run_id)
                    )
                    if cancelled:
                        job[0].set()
            except Exception:
                cancelled = False
                _LOG.exception(
                    "Could not persist cancellation during background shutdown"
                )
        for _, job in jobs:
            thread = job[1]
            if thread.ident is not None:
                thread.join(timeout=max(0, deadline - time.monotonic()))
            if thread.is_alive():
                _LOG.warning("Background run shutdown wait exceeded its time limit")
        self._retry_stop.set()
        self._retry_wakeup.set()
        retry_thread = self._retry_thread
        if retry_thread is not None and retry_thread is not threading.current_thread():
            retry_thread.join(timeout=max(0, deadline - time.monotonic()))
            if retry_thread.is_alive():
                _LOG.warning("Background run shutdown wait exceeded its time limit")

    def _supervise(
        self, run_id, tool_name, query, cancel, completed,
        owner_token=None, attempt=None, lease_expires_at=None,
        outcome_detected=None, run_options=None,
    ):
        process = None
        receiver = sender = None
        timed_out = self._context.Event()
        status, value = "failed", "Background worker failed."
        payload_received = False
        worker_started = False
        ownership_lost = False
        deadline = None
        spool_contains_outcome = False
        if outcome_detected is None:
            outcome_detected = threading.Event()
        if owner_token is None:
            owner_token = secrets.token_hex(16)
            database.ensure_background_run(run_id)
            lease_expires_at = _now_ms() + int(
                (self.limits.timeout_seconds + _LEASE_GRACE_SECONDS) * 1000
            )
            attempt = database.claim_background_run(
                run_id, owner_token, lease_expires_at,
            )
            if attempt is None:
                return
        renew_interval = min(
            _LEASE_RENEW_INTERVAL_SECONDS,
            max(0.1, self.limits.timeout_seconds / 3),
        )
        next_renewal = time.monotonic() + renew_interval
        try:
            if not cancel.is_set() and not self._closed:
                receiver, sender = self._context.Pipe(duplex=False)
                deadline = time.monotonic() + self.limits.timeout_seconds
                process = self._context.Process(
                    target=_worker_entrypoint,
                    args=(
                        _worker, sender, tool_name, query, self.limits.max_output_bytes,
                        deadline, timed_out,
                        (str(self._spool_dir), run_id, attempt, owner_token),
                    ),
                    kwargs={"run_options": run_options},
                )
                with self._lock:
                    state = database.get_background_run_state(run_id)
                    if (
                        cancel.is_set() or self._closed
                    ):
                        pass
                    elif (
                        state is not None and state[0] == "running"
                        and state[1:3] == (attempt, owner_token)
                    ):
                        process.start()
                        worker_started = True
                    elif (
                        state is not None and state[0] == "cancelled"
                        and state[1] == attempt
                    ):
                        cancel.set()
                    else:
                        ownership_lost = True
                sender.close()
                sender = None
                next_state_check = 0.0
                while worker_started:
                    if cancel.is_set() or self._closed:
                        break
                    now = time.monotonic()
                    if now >= next_state_check:
                        try:
                            state = database.get_background_run_state(run_id)
                            if (
                                state is not None and state[0] == "cancelled"
                                and state[1] == attempt
                            ):
                                cancel.set()
                                break
                            if (
                                state is None or state[0] != "running"
                                or state[1:3] != (attempt, owner_token)
                            ):
                                ownership_lost = True
                                break
                        except Exception:
                            _LOG.debug("Could not check background run state", exc_info=True)
                        next_state_check = now + 0.25
                    if now >= next_renewal:
                        new_expiry = _now_ms() + int(
                            (self.limits.timeout_seconds + _LEASE_GRACE_SECONDS) * 1000
                        )
                        try:
                            renewed = database.renew_background_run(
                                run_id, owner_token, attempt, _now_ms(), new_expiry
                            )
                        except Exception:
                            renewed = False
                            _LOG.warning(
                                "Could not renew background run lease for %s",
                                run_id,
                                exc_info=True,
                            )
                        if renewed:
                            lease_expires_at = new_expiry
                            next_renewal = now + renew_interval
                        elif _now_ms() >= lease_expires_at:
                            ownership_lost = True
                            cancel.set()
                            break
                        else:
                            next_renewal = now + min(1.0, renew_interval)
                    remaining = deadline - now
                    ready = receiver.poll(max(0, min(remaining, 0.05)))
                    if cancel.is_set() or self._closed:
                        break
                    if ready:
                        self._mark_outcome_detected(outcome_detected)
                        try:
                            received = receiver.recv_bytes(
                                self.limits.max_output_bytes + 1
                            )
                        except EOFError:
                            if timed_out.is_set() or time.monotonic() >= deadline:
                                status, value = (
                                    "timed_out",
                                    "Background run exceeded its time limit.",
                                )
                        except OSError:
                            status, value = "failed", "Background worker failed."
                            payload_received = True
                            if timed_out.is_set() or time.monotonic() >= deadline:
                                status, value = (
                                    "timed_out",
                                    "Background run exceeded its time limit.",
                                )
                        else:
                            if (
                                timed_out.is_set()
                                or time.monotonic() >= deadline
                            ):
                                status, value = (
                                    "timed_out",
                                    "Background run exceeded its time limit.",
                                )
                                self._mark_outcome_detected(outcome_detected)
                            elif received and received[:1] in (b"S", b"F", b"T"):
                                payload_received = True
                                status = {
                                    b"S": "success", b"F": "failed", b"T": "timed_out"
                                }[received[:1]]
                                value = received[1:].decode("utf-8", errors="replace")
                        break
                    if not process.is_alive():
                        self._mark_outcome_detected(outcome_detected)
                        if timed_out.is_set() or time.monotonic() >= deadline:
                            status, value = (
                                "timed_out",
                                "Background run exceeded its time limit.",
                            )
                        break
                    if remaining <= 0:
                        self._mark_outcome_detected(outcome_detected)
                        status, value = (
                            "timed_out",
                            "Background run exceeded its time limit.",
                        )
                        break
        except Exception:
            _LOG.exception("Background worker could not be supervised")
            if not worker_started:
                status, value = "failed", "Background worker failed."
        finally:
            if process is not None:
                try:
                    _stop_process(process)
                except Exception:
                    _LOG.exception("Could not stop background worker")
                    if not payload_received:
                        status, value = "failed", "Could not stop background worker."
            if receiver is not None:
                receiver.close()
            if sender is not None:
                sender.close()
            completed.set()
            path = self._spool_dir / f"run-{run_id}-{attempt}-{owner_token}.json"
            if ownership_lost:
                _LOG.warning(
                    "Background run %s lost ownership before completion", run_id
                )
                with self._lock:
                    self._jobs.pop(run_id, None)
                return
            try:
                state = database.get_background_run_state(run_id)
                cancelled = (
                    state is not None and state[0] == "cancelled"
                    and state[1] == attempt
                )
                deadline_expired = (
                    worker_started and deadline is not None
                    and (timed_out.is_set() or time.monotonic() >= deadline)
                )
                if cancelled:
                    status, value = "failed", "Run cancelled."
                elif deadline_expired:
                    status, value = (
                        "timed_out", "Background run exceeded its time limit."
                    )
                    self._mark_outcome_detected(outcome_detected)
                elif worker_started and not payload_received:
                    if path.exists():
                        try:
                            record, _ = self._read_spool(path)
                        except (OSError, ValueError):
                            record = None
                        if record is not None and (
                            record["attempt"], record["owner_token"]
                        ) == (attempt, owner_token):
                            status, value = record["status"], record["value"]
                            spool_contains_outcome = True
                        else:
                            status = "indeterminate"
                            value = "Worker outcome is unknown after process termination."
                    else:
                        status = "indeterminate"
                        value = "Worker outcome is unknown after process termination."
                    self._mark_outcome_detected(outcome_detected)
                elif state is not None and state[0] != "running" and not cancelled:
                    ownership_lost = True
                if ownership_lost:
                    _LOG.warning(
                        "Background run %s reached another terminal state", run_id
                    )
                    return
                if not spool_contains_outcome:
                    path = _write_spooled_outcome(
                        self._spool_dir, run_id, attempt, owner_token, status, value
                    )
                if not self._persist_spool_file(path):
                    self._schedule_retry()
            except Exception:
                _LOG.exception("Could not persist background run outcome")
                self._schedule_retry()
            finally:
                with self._lock:
                    self._jobs.pop(run_id, None)
                self._schedule_retry()

    def _retry_pending(self):
        retry_delay = 0.5
        wait_delay = retry_delay
        had_pending = False
        while not self._retry_stop.is_set():
            self._retry_wakeup.wait(wait_delay)
            self._retry_wakeup.clear()
            if self._retry_stop.is_set():
                return
            try:
                self._recover()
                pending = self._has_retryable_spooled_outcomes()
                pending = pending or bool(database.list_background_runs_for_recovery())
            except Exception as exc:
                _LOG.warning(
                    "Background run recovery failed (%s)", type(exc).__name__
                )
                pending = True
            if pending:
                retry_delay = (
                    min(retry_delay * 2, 30) if had_pending else 0.5
                )
                wait_delay = retry_delay
                had_pending = True
            else:
                retry_delay = 0.5
                wait_delay = 5
                had_pending = False
