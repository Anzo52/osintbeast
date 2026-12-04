"""Local browser interface for launching and reviewing authorized tool runs."""

import hmac
import ipaddress
import json
import os
import re
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from background_runs import (
    BackgroundRuns,
    CapacityError,
    IdempotencyConflict,
    StartupPersistenceError,
)
from data.utils import database
from helix_integration import run_helix, validate_options as validate_helix_options
from helix_integration import validate_username as validate_helix_username
from holehe_integration import run_holehe, validate_email
from maigret_integration import run_maigret, validate_username
from sherlock_integration import run_sherlock
from sherlock_integration import validate_username as validate_sherlock_username
from tool_registry import get_tool_metadata

RUNNABLE_TOOLS = {
    "holehe": ("email", validate_email, lambda value: run_holehe(value)["output"]),
    "maigret": ("username", validate_username, run_maigret),
    "helix": ("username", validate_helix_username, run_helix),
    "sherlock": ("username", validate_sherlock_username, run_sherlock),
}
HELIX_OPTION_SCHEMA = [
    {"name": "sources", "label": "Sources", "type": "select", "multiple": True,
     "default": ["builtin"], "choices": [
         {"value": "builtin", "label": "Built-in"},
         {"value": "all", "label": "All sources"},
         {"value": "wmn", "label": "WhatsMyName"},
         {"value": "sherlock", "label": "Sherlock"},
         {"value": "maigret", "label": "Maigret"},
         {"value": "fediverse", "label": "Fediverse"},
     ]},
    {"name": "nsfw", "label": "Include NSFW sources", "type": "checkbox", "default": False},
    {"name": "concurrency", "label": "Concurrency (blank uses Helix default)", "type": "number", "default": "", "min": 1, "max": 1000},
    {"name": "controls", "label": "Verification controls (blank uses Helix default)", "type": "number", "default": "", "min": 3, "max": 20},
    {"name": "include_off", "label": "Include disabled sites", "type": "checkbox", "default": False},
    {"name": "recover", "label": "Retry inconclusive checks", "type": "checkbox", "default": True},
    {"name": "as_browser", "label": "Use browser-like requests where supported", "type": "checkbox", "default": False},
    {"name": "purpose", "label": "Purpose / reason for this scan", "type": "text", "default": ""},
]
TOOL_OPTION_SCHEMAS = {"helix": HELIX_OPTION_SCHEMA}
TOOL_OPTION_VALIDATORS = {"helix": validate_helix_options}

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,256}\Z")
IDEMPOTENCY_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{16,128}\Z")


def _configured_tokens():
    """Validate token shape and separation; entropy is an operator responsibility."""
    operator = os.getenv("OSINTBEAST_OPERATOR_TOKEN")
    viewer = os.getenv("OSINTBEAST_VIEWER_TOKEN")
    tokens = {"operator": operator, "viewer": viewer}
    if any(
        not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token)
        for token in tokens.values()
    ):
        raise RuntimeError(
            "Set OSINTBEAST_OPERATOR_TOKEN and OSINTBEAST_VIEWER_TOKEN to "
            "separate 32-256 character URL-safe tokens generated with a "
            "cryptographically secure random generator. Entropy is not "
            "verified by the application."

        )
    if hmac.compare_digest(operator.encode("ascii"), viewer.encode("ascii")):
        raise RuntimeError("Operator and viewer tokens must be different.")
    return tokens


def _resolve_loopback_host(host):
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if host.lower() != "localhost":
            raise ValueError("The web UI may only bind to a loopback address.")
        try:
            results = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            addresses = {
                ipaddress.ip_address(result[4][0].split("%", 1)[0])
                for result in results
            }
        except (OSError, ValueError) as exc:
            raise ValueError(
                "The web UI may only bind to a loopback address."
            ) from exc
        if not addresses or any(not address.is_loopback for address in addresses):
            raise ValueError("The web UI may only bind to a loopback address.")
        address = next(
            (item for item in addresses if item.version == 4),
            next(iter(addresses)),
        )
    if not address.is_loopback:
        raise ValueError("The web UI may only bind to a loopback address.")
    return address


def _create_http_server(address, port):
    server_class = ThreadingHTTPServer
    if address.version == 6:
        class IPv6ThreadingHTTPServer(ThreadingHTTPServer):
            address_family = socket.AF_INET6

        server_class = IPv6ThreadingHTTPServer
    return server_class((str(address), port), WebHandler)

INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>OSINT Beast · Authorized Runs</title>
  <style>
    body { font: 16px system-ui, sans-serif; line-height: 1.5; margin: 2rem auto; max-width: 52rem; padding: 0 1rem; color: #17202a; }
    .notice { border-left: 4px solid #a34a00; background: #fff4e5; padding: .8rem 1rem; }
    label { display: block; margin: 1rem 0 .25rem; }
    input, select, button { font: inherit; padding: .45rem; }
    input[type="text"], input[type="email"], select { max-width: 32rem; width: 100%; }
    button { cursor: pointer; }
    #authorization { display: inline; }
    #runs button { display: block; margin: .4rem 0; }
    pre { background: #f3f5f7; border: 1px solid #d5d9dc; overflow: auto; padding: 1rem; white-space: pre-wrap; overflow-wrap: anywhere; }
    [role="alert"] { color: #9c1c1c; }
  </style>
</head>
<body>
  <h1>Authorized tool runs</h1>
  <p class="notice"><strong>Authorization required:</strong> Only run checks against accounts and data you own or are explicitly authorized to assess. Results may contain sensitive information. This interface is local-only; keep access to this machine and its database restricted.</p>
  <form id="launch">
    <label for="tool">Registered tool</label>
    <select id="tool" required></select>
    <label id="input-label" for="query">Input</label>
    <input id="query" type="text" required autocomplete="off">
    <div id="tool-options"></div>
    <p><label id="authorization"><input id="authorized" type="checkbox" required> I am authorized to run this check.</label></p>
    <button id="submit" type="submit">Launch run</button>
  </form>
  <p id="message" role="status" aria-live="polite"></p>
  <p id="error" role="alert"></p>
  <h2>Recent runs</h2>
  <div id="runs"></div>
  <section id="detail" hidden>
    <h2 id="detail-title">Run details</h2>
    <p id="detail-status"></p>
    <pre id="detail-output"></pre>
  </section>
  <script>
    const toolSelect = document.querySelector("#tool");
    const inputLabel = document.querySelector("#input-label");
    const queryInput = document.querySelector("#query");
    const error = document.querySelector("#error");
    let toolDefinitions = [];
    async function request(url, options) {
      let token = sessionStorage.getItem("osintbeastToken");
      if (!token) token = window.prompt("Enter an OSINT Beast access token:");
      if (!token) throw new Error("Authentication is required.");
      const requestOptions = { ...options, headers: {
        ...(options?.headers || {}),
        "Authorization": ["Bearer", token].join(" ")
      }};
      const response = await fetch(url, requestOptions);
      if (response.status === 401) {
        sessionStorage.removeItem("osintbeastToken");
        throw new Error("Authentication failed.");
      }
      if (token) sessionStorage.setItem("osintbeastToken", token);
      const body = await response.json();
      if (!response.ok) {
        const run = Number.isSafeInteger(body.id) ? ` Run #${body.id}.` : "";
        throw new Error((body.error || "Request failed.") + run);
      }
      return body;
    }

    async function loadTools() {
      const tools = await request("/api/tools");
      for (const tool of tools) {
        const option = document.createElement("option");
        option.value = tool.name;
        option.textContent = `${tool.name} — ${tool.description}`;
        option.dataset.input = tool.input;
        toolSelect.append(option);
      }
      toolDefinitions = tools;
      updateInputLabel();
      renderToolOptions();
    }

    function updateInputLabel() {
      const input = toolSelect.selectedOptions[0]?.dataset.input || "input";
      inputLabel.textContent = input === "email" ? "Email address" : "Username";
      queryInput.type = input === "email" ? "email" : "text";
      queryInput.autocomplete = input === "email" ? "email" : "off";
    }

    function renderToolOptions() {
      const container = document.querySelector("#tool-options");
      container.replaceChildren();
      const definition = toolDefinitions.find(item => item.name === toolSelect.value);
      for (const field of (definition?.options || [])) {
        const label = document.createElement("label");
        label.textContent = field.label;
        const control = document.createElement(field.type === "select" ? "select" : "input");
        control.dataset.option = field.name;
        if (field.type === "select") {
          control.multiple = Boolean(field.multiple);
          control.size = field.multiple ? Math.min(field.choices.length, 6) : 1;
          for (const choice of field.choices) {
            const option = document.createElement("option");
            option.value = choice.value;
            option.textContent = choice.label;
            option.selected = field.multiple
              ? field.default.includes(choice.value)
              : field.default === choice.value;
            control.append(option);
          }
        } else if (field.type === "checkbox") {
          control.type = "checkbox";
          control.checked = Boolean(field.default);
        } else {
          control.type = field.type;
          control.value = field.default ?? "";
          if (field.type === "number") {
            control.min = field.min;
            control.max = field.max;
            control.placeholder = "Use Helix default";
          }
        }
        if (control.multiple && field.name === "sources") {
          control.addEventListener("change", () => {
            const selected = Array.from(control.selectedOptions, item => item.value);
            if (selected.includes("all")) {
              for (const option of control.options) option.selected = option.value === "all";
            } else if (selected.includes("builtin") && selected.length > 1) {
              for (const option of control.options) if (option.value === "builtin") option.selected = false;
            } else if (!selected.length) {
              for (const option of control.options) if (option.value === "builtin") option.selected = true;
            }
            clearPendingKey();
          });
        } else {
          control.addEventListener("change", clearPendingKey);
        }
        control.addEventListener("input", clearPendingKey);
        label.append(control);
        container.append(label);
      }
    }

    function collectToolOptions() {
      const options = {};
      for (const control of document.querySelectorAll("#tool-options [data-option]")) {
        const name = control.dataset.option;
        if (control.tagName === "SELECT") {
          const selected = Array.from(control.selectedOptions, item => item.value);
          options[name] = control.multiple
            ? (selected.includes("all") ? "all" : selected.includes("builtin") ? "builtin" : selected)
            : selected[0];
        } else if (control.type === "checkbox") {
          options[name] = control.checked;
        } else if (control.type === "number") {
          options[name] = control.value === "" ? null : Number(control.value);
        } else {
          options[name] = control.value;
        }
      }
      return options;
    }

    async function loadRuns() {
      const runs = await request("/api/runs?limit=20");
      const container = document.querySelector("#runs");
      container.replaceChildren();
      if (!runs.length) {
        container.textContent = "No runs have been recorded.";
        return;
      }
      for (const run of runs) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = `Run #${run.id} · ${run.tool} · ${run.input} · ${run.status}`;
        button.addEventListener("click", () => loadRun(run.id));
        container.append(button);
      }
    }

    async function loadRun(id) {
      const run = await request(`/api/runs/${id}`);
      document.querySelector("#detail").hidden = false;
      document.querySelector("#detail-title").textContent = `Run #${run.id} · ${run.tool}`;
      document.querySelector("#detail-status").textContent =
        `${run.status} · ${run.input} · started ${run.started_at}` +
        (run.finished_at ? ` · finished ${run.finished_at}` : "");
      document.querySelector("#detail-output").textContent = run.result || run.error || "";
      await loadRuns();
      if (run.status === "running" || run.status === "queued")
        setTimeout(() => loadRun(id).catch(showError), 1500);
    }

    function showError(reason) {
      error.textContent = reason.message;
    }

    const pendingKeyName = "osintbeast-pending-run";
    function clearPendingKey() {
      sessionStorage.removeItem(pendingKeyName);
    }
    async function submissionFingerprint(key, tool, input, options) {
      const bytes = new TextEncoder().encode(JSON.stringify([key, tool, input, options]));
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
    }
    toolSelect.addEventListener("change", () => {
      clearPendingKey();
      updateInputLabel();
      renderToolOptions();
    });
    queryInput.addEventListener("input", clearPendingKey);
    document.querySelector("#launch").addEventListener("submit", async event => {
      event.preventDefault();
      error.textContent = "";
      const message = document.querySelector("#message");
      const submit = document.querySelector("#submit");
      const submittedTool = toolSelect.value;
      const submittedInput = queryInput.value;
      const authorized = document.querySelector("#authorized").checked;
      const submittedOptions = collectToolOptions();
      submit.disabled = true;
      message.textContent = "Submitting run…";
      try {
        let pending;
        try {
          pending = JSON.parse(sessionStorage.getItem(pendingKeyName));
        } catch {
          pending = null;
        }
        let idempotencyKey = pending?.key;
        if (!idempotencyKey || pending.tool !== submittedTool ||
            pending.fingerprint !== await submissionFingerprint(
              idempotencyKey, submittedTool, submittedInput, submittedOptions
            )) {
          idempotencyKey = crypto.randomUUID();
          pending = {
            key: idempotencyKey,
            tool: submittedTool,
            fingerprint: await submissionFingerprint(
              idempotencyKey, submittedTool, submittedInput, submittedOptions
            )
          };
          sessionStorage.setItem(pendingKeyName, JSON.stringify(pending));
        }
        const run = await request("/api/runs", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "Idempotency-Key": idempotencyKey
          },
          body: JSON.stringify({
            tool: submittedTool,
            input: submittedInput,
            options: submittedOptions,
            authorized
          })
        });
        clearPendingKey();
        message.textContent = `Run #${run.id} is ${run.status}.`;
        await loadRun(run.id);
      } catch (reason) {
        message.textContent = "";
        showError(reason);
      } finally {
        submit.disabled = false;
      }
    });

    loadTools().then(loadRuns).catch(showError);
  </script>
</body>
</html>
"""


class WebHandler(BaseHTTPRequestHandler):
    server_version = "OSINTBeast"

    def _has_local_host(self):
        host_header = self.headers.get("Host", "")
        try:
            host = urlsplit(f"//{host_header}")
            hostname = host.hostname
            port = host.port
        except ValueError:
            return False
        if (
            not hostname
            or host.username
            or host.password
            or host.path
            or host.query
            or host.fragment
            or port != self.server.server_port
        ):
            return False
        if hostname.lower() == "localhost":
            return True
        try:
            return ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            return False

    def _has_same_origin(self):
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        try:
            parsed = urlsplit(origin)
        except ValueError:
            return False
        return (
            parsed.scheme == "http"
            and parsed.netloc.lower() == host.lower()
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
            and not parsed.username
            and not parsed.password
        )

    def _send(self, status, body, content_type, headers=None):
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(encoded)

    def _send_json(self, status, payload, headers=None):
        self._send(
            status,
            json.dumps(payload, ensure_ascii=False),
            "application/json; charset=utf-8",
            headers=headers,
        )

    def _authenticate(self, required_role):
        try:
            tokens = _configured_tokens()
        except RuntimeError as exc:
            self._send_json(503, {"error": str(exc)})
            return False
        authorization = self.headers.get("Authorization", "")
        scheme, separator, credential = authorization.partition(" ")
        if (
            scheme.lower() != "bearer"
            or not separator
            or not credential
            or " " in credential
        ):
            self._send_json(
                401,
                {"error": "Authentication required."},
                headers={"WWW-Authenticate": "Bearer"},
            )
            return False
        supplied = credential.encode("utf-8")
        if hmac.compare_digest(supplied, tokens["operator"].encode("ascii")):
            role = "operator"
        elif hmac.compare_digest(supplied, tokens["viewer"].encode("ascii")):
            role = "viewer"
        else:
            self._send_json(
                401,
                {"error": "Invalid credentials."},
                headers={"WWW-Authenticate": "Bearer"},
            )
            return False
        if required_role == "operator" and role != "operator":
            self._send_json(403, {"error": "Operator role required."})
            return False
        return True

    def _run_payload(self, row, detail=False):
        payload = {
            "id": row[0],
            "tool": row[1],
            "input": row[2],
            "status": row[3],
        }
        if detail:
            payload.update({
                "result": row[4],
                "error": row[5],
                "started_at": row[6],
                "finished_at": row[7],
            })
        else:
            payload.update({"started_at": row[4], "finished_at": row[5]})
        return payload

    def do_GET(self):
        if not self._has_local_host():
            self._send_json(403, {"error": "Use the local interface host."})
            return
        path = urlsplit(self.path)
        if path.path == "/":
            self._send(200, INDEX_HTML, "text/html; charset=utf-8")
            return
        if not self._authenticate("viewer"):
            return
        try:
            if path.path == "/api/tools":
                tools = []
                for name, (input_kind, _, _) in RUNNABLE_TOOLS.items():
                    metadata = get_tool_metadata(name)
                    tools.append({
                        "name": name,
                        "input": input_kind,
                        "description": metadata["notes"],
                        "options": TOOL_OPTION_SCHEMAS.get(name, []),
                    })
                self._send_json(200, tools)
            elif path.path == "/api/runs":
                from urllib.parse import parse_qs

                database.reconcile_stale_tool_runs()
                values = parse_qs(path.query).get("limit", ["20"])
                limit = int(values[0])
                self._send_json(
                    200,
                    [
                        self._run_payload(row)
                        for row in database.list_tool_runs(
                            limit
                        )
                    ],
                )
            elif path.path.startswith("/api/runs/"):
                run_id_text = path.path.removeprefix("/api/runs/")
                if not run_id_text.isdecimal():
                    self._send_json(404, {"error": "Run not found."})
                    return
                self.server.run_service.status(int(run_id_text))
                database.reconcile_stale_tool_runs()
                row = database.get_tool_run(
                    int(run_id_text)
                )
                if row is None:
                    self._send_json(404, {"error": "Run not found."})
                else:
                    self._send_json(200, self._run_payload(row, detail=True))
            else:
                self._send_json(404, {"error": "Not found."})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except database.DATABASE_ERRORS:
            self._send_json(500, {"error": "Could not access the run database."})
        except RuntimeError:
            self._send_json(503, {"error": "Could not persist the run outcome. Try again later."})

    def do_POST(self):
        if not self._has_local_host():
            self._send_json(403, {"error": "Use the local interface host."})
            return
        if not self._authenticate("operator"):
            return
        if not self._has_same_origin():
            self._send_json(403, {"error": "Run requests must come from this interface."})
            return
        if self.headers.get_content_type() != "application/json":
            self._send_json(415, {"error": "Run requests must use application/json."})
            return
        if urlsplit(self.path).path != "/api/runs":
            self._send_json(404, {"error": "Not found."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 16_384:
                self._send_json(400, {"error": "Request body must be between 1 and 16384 bytes."})
                return
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("A JSON object is required.")
            if payload.get("authorized") is not True:
                self._send_json(403, {"error": "Confirm that you are authorized before launching a run."})
                return
            tool_name = payload.get("tool")
            tool = RUNNABLE_TOOLS.get(tool_name) if isinstance(tool_name, str) else None
            if tool is None:
                self._send_json(400, {"error": "Choose a supported registered tool."})
                return
            input_kind, validator, _ = tool
            query_text = validator(payload.get("input"))
            raw_options = payload.get("options", {})
            options_validator = TOOL_OPTION_VALIDATORS.get(tool_name)
            if options_validator is not None:
                run_options = options_validator(raw_options)
            elif raw_options in (None, {}):
                run_options = None
            else:
                raise ValueError(f"{tool_name} does not accept run options.")
            idempotency_key = self.headers.get("Idempotency-Key", "")
            if not IDEMPOTENCY_KEY_PATTERN.fullmatch(idempotency_key):
                self._send_json(400, {"error": "A valid Idempotency-Key is required."})
                return
            run_id = self.server.run_service.submit(
                tool_name, query_text, idempotency_key=idempotency_key,
                options=run_options,
            )
            row = database.get_tool_run(run_id)
            self._send_json(202, {
                "id": run_id,
                "tool": tool_name,
                "input": row[2],
                "input_kind": input_kind,
                "status": row[3],
            })
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "Request body must contain valid JSON."})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except IdempotencyConflict as exc:
            self._send_json(409, {"error": str(exc)})
        except CapacityError:
            self._send_json(503, {"error": "Background run capacity reached. Try again later."})
        except StartupPersistenceError as exc:
            self._send_json(503, {
                "error": "Could not persist the run outcome. Retry status later.",
                "id": exc.run_id,
            })
        except (RuntimeError, OSError):
            self._send_json(503, {"error": "The tool run could not be started. Try again later."})
        except database.DATABASE_ERRORS:
            self._send_json(500, {"error": "Could not access the run database."})

    def log_message(self, format, *args):
        pass

    def _reject_method(self):
        if not self._has_local_host():
            self._send_json(403, {"error": "Use the local interface host."})
            return
        if not self._authenticate("viewer"):
            return
        self._send_json(405, {"error": "Method not allowed."})

    do_HEAD = _reject_method
    do_PUT = _reject_method
    do_PATCH = _reject_method
    do_DELETE = _reject_method
    do_OPTIONS = _reject_method


def create_server(host="127.0.0.1", port=8000):
    """Create an initialized, authenticated web server."""
    address = _resolve_loopback_host(host)
    _configured_tokens()
    database.setup_database()
    service = BackgroundRuns()
    try:
        server = _create_http_server(address, port)
    except Exception:
        service.close()
        raise
    server.run_service = service
    server.daemon_threads = True
    return server


def serve(host="127.0.0.1", port=8000):
    """Serve the web UI on loopback by default."""
    server = create_server(host, port)
    address = server.server_address[0]
    displayed_host = f"[{address}]" if server.address_family == socket.AF_INET6 else address
    print(f"OSINT Beast web UI: http://{displayed_host}:{server.server_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            server.server_close()
        finally:
            server.run_service.close()


if __name__ == "__main__":
    serve()
