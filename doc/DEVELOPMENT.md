# Development guide

## Development environment

Use Python 3.10 or later. From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pip install -e ".[maigret,helix,sherlock,mysql]"
```

Install only the optional extras needed for your work. The `dev` extra includes pytest and Ruff.

## Tests and lint

```bash
python -m pytest -q
python -m ruff check --select E4,E7,E9,F src data tests
```

Tests should mock network requests and external tool execution. A normal test run should not contact third-party services or perform live scans. MySQL storage tests use a mocked SQLAlchemy engine; standard CI does not require a live MySQL server. Some optional integration tests are skipped when their extra is absent.

GitHub Actions runs tests and lint checks across declared Python versions. Check workflow results before requesting merge.

## Architecture

- `src/main.py`: CLI entry point, menu, and command parser.
- `src/*_integration.py`: first-party wrappers and validators for external tools.
- `src/tool_registry.py`: allowlisted tool metadata and reviewed repository URLs.
- `src/tool_runs.py`: synchronous run execution and isolated worker handling.
- `src/background_runs.py`: bounded background execution, cancellation, leases, recovery, and durable outcome spooling.
- `src/web_ui.py`: authenticated loopback browser interface using background runs.
- `src/web_api.py`: standalone role-based loopback HTTP API.
- `src/web.py`: separate Flask compatibility API.
- `src/backend_services.py`: narrow application service boundary.
- `src/result_schema.py` and `src/result_adapters.py`: versioned result contract and opt-in adapters.
- `data/utils/storage.py`: SQLite and MySQL storage implementations.
- `data/utils/database.py`: database configuration and persistence functions.
- `data/schemas/`: SQLite and MySQL schemas.
- `tests/`: automated tests.

Keep menu/input/output concerns separate from reusable services. Web routes must use narrow service and persistence operations; do not pass user-controlled SQL, table names, or query fragments into the storage layer.

## Normalized results

`result_schema.NormalizedResult` and `Finding` are dataclasses with `to_dict`, `to_json`, `from_dict` and `from_json` on the result. Version `1.0` is the only supported version; deserialization rejects missing or unsupported versions. The contract contains the tool, original run status, normalization status (`complete`, `partial`, or `not_attempted`), findings, start and finish timestamps, errors, warnings, diagnostics, raw output and an optional caller-supplied raw-output reference. Timestamps are text supplied by the caller, preferably ISO 8601 with a timezone; missing values are null, not inferred. A finding contains a classification, uncertainty, source tool, source name, optional URL and observation timestamp, and original record details.

Use `result_adapters.normalize_result(tool, output, *, status="success", started_at=None, finished_at=None, error=None, raw_output_ref=None)` with `helix`, `maigret`, `sherlock`, or `holehe`. Pass the integration's returned JSON text (for Holehe, its `output` field), or the untruncated `resultText` of a historical run. Pass its actual status, timestamps and error separately when available. The adapter does not execute tools or access the database. For example:

```python
from result_adapters import normalize_result

result = normalize_result("holehe", '[{"name":"Example","exists":true}]')
assert result.findings[0].uncertainty == "unverified"
payload = result.to_json()
```

Tool-reported matches are `reported_match`/`unverified`; Helix's unconfirmed entries are `unconfirmed_match`/`unconfirmed`. Neither is an identity claim, including Helix's tool-confirmed accounts. Native collectors can construct `NormalizedResult` and `Finding` directly, supplying source attribution, actual timestamps and diagnostics. Reserve `identity_claim`/`independently_verified` for independently verified claims with supporting provenance in details; the model cannot itself verify them. Never promote a tool match merely because a tool reported it.

Malformed output or records yield diagnostics and partial normalization while preserving the original run status and any usable findings. Missing output on a non-successful run is `not_attempted`; an empty valid list is complete, not proof of absence. Raw output is the integration's existing filtered output, not necessarily the complete upstream response; omitted negative checks and tool diagnostics cannot be recovered. The raw reference is an opaque caller-provided identifier, not automatically dereferenced. Output, references, finding details, and diagnostics may contain sensitive data; protect them like existing stored results.

Existing execution, storage, historical records, CLI and HTTP responses are unchanged. Normalization is opt-in and does not migrate or rewrite records. A capped or truncated saved-result listing is not a reliable normalization input. No formatter or normalized HTTP endpoint is implemented yet.

## Planned architecture

Retain the modular monolith and existing execution and storage boundaries. Keep raw observations, provenance and diagnostics distinct from analytical claims. Render the same result contract in the CLI, browser and exports in future work. Preserve legacy records and avoid database migrations without an explicit compatibility plan.

Prefer native modules for shared application capabilities and external adapters for specialized collection. Review licenses and maintenance costs before adopting upstream code or datasets. Consolidate existing HTTP interfaces incrementally rather than adding another server. See the [roadmap](ROADMAP.md) for sequencing.

## Sensitive input and integrations

Prefer supported in-process Python APIs. Sensitive inputs must not be placed in subprocess arguments, environment variables, logs, or echoed prompts. If an integration requires an external process, it must accept input over stdin or another private pipe before it can be safely integrated.

Do not assume child-process output isolation prevents tools from writing their own files or sending data over the network. Test the actual security boundary being claimed.

## Persistence and concurrency

Use the shared storage interface and parameterized persistence operations. Preserve intended behavior across SQLite and MySQL. MySQL concurrency behavior must be tested around unique constraints and transaction isolation; avoid locking reads for absent idempotency keys where gap locks can deadlock concurrent inserts.

Background execution is at-least-once under recovery, not exactly-once. Persisted state, lease ownership, attempt identifiers, and idempotency records must remain consistent across restarts and concurrent service instances. Add regression coverage for restart and concurrency behavior.

## Pull requests

- Keep changes focused and describe the behavior being changed.
- Add regression tests for bug fixes and security boundaries.
- Update relevant documentation when behavior or configuration changes.
- Check internal links and command examples.
- Never include real tokens, passwords, target identifiers, or result data in commits or test fixtures.
- Do not merge until CI and review are complete.
