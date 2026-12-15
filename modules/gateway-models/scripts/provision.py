"""Provision CAPSTONE-D service keys through the local LiteLLM admin API."""

import argparse
import hashlib
import http.client
import json
import os
import re
import stat
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode


REPO_ROOT = Path(__file__).resolve().parents[3]
SERVER_PORTS = {"data": 28112, "knowledge": 28113, "actions": 28114}
SERVER_IDS = tuple(SERVER_PORTS)
# An empty MCP grant can inherit grants in LiteLLM v1.111.0.
NO_MCP = ("no-mcp-servers",)
CHAT = ("/v1/chat/completions", "/mcp")
EMBEDDINGS = ("/v1/embeddings",)
MASTER = "LITELLM_MASTER_KEY"
TOKEN = r"sk-[A-Za-z0-9_-]{21,}"
ASSIGNMENT = re.compile(r"^[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z_0-9]*)[ \t]*(?:=(.*))?$")
QUOTED = re.compile(r"""^[ \t]*(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""")
LITERAL = re.compile(
    rf"""[ \t]*(?:({TOKEN})|'({TOKEN})'|"({TOKEN})"|''|"")?[ \t]*(?:[ \t]+\#.*)?"""
)


class ProvisionError(Exception):
    """A diagnostic containing only safe operation names and status codes."""


@dataclass(frozen=True)
class ServiceKey:
    variable: str
    alias: str
    model: str
    servers: tuple[str, ...]
    routes: tuple[str, ...]
    budget: float
    rpm: int

    def policy(self):
        return {
            "key_alias": self.alias,
            "models": [self.model],
            "allowed_routes": list(self.routes),
            "max_budget": self.budget,
            "rpm_limit": self.rpm,
            "object_permission": {"mcp_servers": list(self.servers)},
        }


KEYS = (
    ServiceKey("LITELLM_AGENT_KEY", "capstone-agent-api", "llm", SERVER_IDS, CHAT, 1.00, 60),
    ServiceKey("LITELLM_RESEARCH_KEY", "capstone-research-agent", "llm", ("knowledge",), CHAT, 0.50, 30),
    ServiceKey("LITELLM_PIPELINE_KEY", "capstone-pipeline", "embed", NO_MCP, EMBEDDINGS, 0.10, 120),
    ServiceKey("MCP_LITELLM_API_KEY", "capstone-mcp-knowledge", "embed", NO_MCP, EMBEDDINGS, 0.10, 60),
)
METRICS_KEY = ServiceKey(
    "LITELLM_METRICS_KEY", "capstone-prometheus", "no-default-models", NO_MCP,
    ("/metrics", "/metrics/"), 0.10, 60,
)


class DotEnv:
    def __init__(self, text, keys=KEYS):
        self.lines = text.splitlines(keepends=True)
        self.newline = "\r\n" if "\r\n" in text else "\n"
        self.entries = {}
        names = {MASTER, *(key.variable for key in keys)}
        for index, line in enumerate(self.lines):
            match = ASSIGNMENT.fullmatch(line.rstrip("\r\n"))
            if match is None:
                continue
            name, value = match.groups()
            if value and value.lstrip().startswith(("'", '"')) and not QUOTED.match(value):
                # A line inside a multiline value must never be interpreted as a key.
                raise ProvisionError(".env must use single-line values for provisioning.")
            if name not in names:
                continue
            if name in self.entries:
                raise ProvisionError(f"Duplicate {name} in .env.")
            literal = LITERAL.fullmatch(value or "")
            if literal is None or value is None:
                raise ProvisionError(f"{name} must use a literal key or an empty assignment in .env.")
            self.entries[name] = (index, next((item for item in literal.groups() if item), None))

    def get(self, name):
        return self.entries.get(name, (None, None))[1]

    def put(self, name, value):
        index, _ = self.entries.get(name, (None, None))
        line = f"{name}={value}{self.newline}"
        if index is None:
            if self.lines and not self.lines[-1].endswith("\n"):
                self.lines[-1] += self.newline
            index = len(self.lines)
            self.lines.append(line)
        else:
            self.lines[index] = line
        self.entries[name] = (index, value)


def read_env(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ProvisionError("Root .env must be a regular file.")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, encoding="utf-8", newline="") as file:
        if os.fstat(file.fileno()).st_nlink != 1:
            raise ProvisionError("Root .env must have a single hard link.")
        if os.name == "posix":
            os.fchmod(file.fileno(), 0o600)
            if stat.S_IMODE(os.fstat(file.fileno()).st_mode) != 0o600:
                raise ProvisionError("The filesystem must support mode 0600 for .env.")
        return file.read()


@contextmanager
def provisioning_lock(path):
    lock = path.with_name(".env.provision.lock")
    if lock.is_symlink():
        raise ProvisionError("The provisioning lock must be a regular file.")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ProvisionError("The provisioning lock must be a regular file.")
        try:
            if os.name == "nt":
                import msvcrt

                # Windows byte-range locks can start at offset zero on an empty file.
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ProvisionError("Cannot acquire the .env lock. Another provisioner may be active.") from None
        yield
    finally:
        # Closing the descriptor releases the lock after success, failure, or process exit.
        os.close(fd)


def write_env(path, env, expected):
    if read_env(path) != expected:
        raise ProvisionError("Root .env changed during provisioning.")
    temp_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent, prefix=".env.", delete=False
        ) as temp:
            temp_path = Path(temp.name)
            if os.name == "posix" and stat.S_IMODE(os.fstat(temp.fileno()).st_mode) != 0o600:
                raise ProvisionError("The filesystem must support mode 0600 for .env updates.")
            temp.writelines(env.lines)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


class LiteLLM:
    def __init__(self, master, port=28108):
        self.master = master
        self.port = port

    def request(self, endpoint, *, query=None, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        path = f"{endpoint}?{urlencode(query)}" if query else endpoint
        headers = {"Authorization": f"Bearer {self.master}", "Accept": "application/json"}
        try:
            if body is None:
                connection.request("GET", path, headers=headers)
            else:
                headers["Content-Type"] = "application/json"
                connection.request("POST", path, json.dumps(body), headers=headers)
            response = connection.getresponse()
            if not 200 <= response.status < 300:
                raise ProvisionError(f"LiteLLM {endpoint} returned HTTP {response.status}.")
            data = response.read(1_048_577)
            if len(data) > 1_048_576:
                raise ProvisionError(f"LiteLLM {endpoint} returned an oversized response.")
            return json.loads(data)
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            raise ProvisionError(f"LiteLLM {endpoint} request failed.") from None
        finally:
            connection.close()


def token_hash(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def verify_registry(api):
    servers = api.request("/v1/mcp/server")
    if not isinstance(servers, list) or any(
        not isinstance(server, dict) or server.get("allow_all_keys") is not False for server in servers
    ):
        raise ProvisionError("MCP registry must have allow_all_keys disabled on every server.")
    for alias, port in SERVER_PORTS.items():
        matches = [server for server in servers if server.get("server_id") == alias]
        if len(matches) != 1 or matches[0].get("server_name") != alias:
            raise ProvisionError(f"MCP registry must contain server name and ID {alias}.")
        server = matches[0]
        if (
            server.get("alias") not in (None, alias)
            or server.get("transport") != "http"
            or server.get("auth_type") != "none"
            or any(server.get(field) for field in ("static_headers", "extra_headers", "mcp_access_groups"))
            or server.get("url") != f"http://mcp-{alias}:{port}/mcp"
        ):
            raise ProvisionError(f"MCP registry route or upstream differs for {alias}.")


def find_key(api, key):
    result = api.request("/key/list", query={"key_alias": key.alias, "size": 2})
    rows = result.get("keys") if isinstance(result, dict) else None
    if not isinstance(rows, list) or result.get("total_count") != len(rows) or len(rows) > 1:
        raise ProvisionError(f"{key.alias}: expected zero or one matching key in LiteLLM.")
    if not rows:
        return None
    if not isinstance(rows[0], str) or not re.fullmatch(r"[0-9a-f]{64}", rows[0]):
        raise ProvisionError(f"{key.alias}: LiteLLM did not return a key hash.")
    return rows[0]


def verify_key(api, key, digest):
    result = api.request("/key/info", query={"key": digest})
    row = result.get("info") if isinstance(result, dict) else None
    permission = row.get("object_permission") if isinstance(row, dict) else None
    metadata = row.get("metadata") if isinstance(row, dict) else None
    if (
        not isinstance(permission, dict)
        # LiteLLM applies temporary increases at auth time. Dynamic RPM can
        # suspend enforcement while the requested model is healthy.
        or (metadata is not None and (
            not isinstance(metadata, dict)
            or "temp_budget_increase" in metadata
            or "temp_budget_expiry" in metadata
            or metadata.get("rpm_limit_type") not in (None, "best_effort_throughput", "guaranteed_throughput")
        ))
        or row.get("status") != "active"
        or row.get("key_alias") != key.alias
        or row.get("models") != [key.model]
        or not same_list(row.get("allowed_routes"), key.routes)
        or type(row.get("max_budget")) not in (int, float)
        or row["max_budget"] != key.budget
        or type(row.get("rpm_limit")) is not int
        or row["rpm_limit"] != key.rpm
        or not same_list(permission.get("mcp_servers"), key.servers)
        or any(
            value for field, value in permission.items()
            if field not in {"object_permission_id", "mcp_servers"}
        )
        or any(row.get(field) for field in (
            "aliases", "access_group_ids", "team_id", "organization_id", "project_id",
            "agent_id", "expires", "budget_id", "budget_duration", "budget_reset_at", "auto_rotate",
            "budget_fallbacks", "budget_limits", "permissions", "config", "router_settings",
        ))
    ):
        raise ProvisionError(f"{key.alias}: stored key policy differs from the required policy.")


def same_list(actual, expected):
    return isinstance(actual, list) and sorted(actual, key=str) == sorted(expected)


def provision(path, *, metrics=False, port=28108):
    keys = (*KEYS, METRICS_KEY) if metrics else KEYS
    original = read_env(path)
    env = DotEnv(original, keys)
    master = env.get(MASTER)
    if not master:
        raise ProvisionError("Set LITELLM_MASTER_KEY in root .env before provisioning.")
    for name in (MASTER, *(key.variable for key in keys)):
        if name in os.environ and os.environ[name] != env.get(name):
            raise ProvisionError(f"Unset the shell override for {name} before provisioning.")

    api = LiteLLM(master, port)
    verify_registry(api)
    missing = []
    for key in keys:
        value = env.get(key.variable)
        digest = find_key(api, key)
        if value is None and digest is None:
            missing.append(key)
            continue
        if value is None or value == master or token_hash(value) != digest:
            raise ProvisionError(f"{key.alias}: reconcile the LiteLLM alias with {key.variable} in .env.")
        verify_key(api, key, digest)
        print(f"Verified {key.alias}.")

    for key in missing:
        if read_env(path) != original:
            raise ProvisionError("Root .env changed during provisioning.")
        try:
            result = api.request("/key/generate", body=key.policy())
            value = result.get("key") if isinstance(result, dict) else None
            if not isinstance(value, str) or not re.fullmatch(TOKEN, value) or value == master:
                raise ProvisionError("LiteLLM did not return a valid generated key.")
            digest = token_hash(value)
            if find_key(api, key) != digest:
                raise ProvisionError("LiteLLM did not register the expected alias and key.")
            verify_key(api, key, digest)
            env.put(key.variable, value)
            write_env(path, env, original)
        except (ProvisionError, OSError, UnicodeError) as exc:
            detail = str(exc) if isinstance(exc, ProvisionError) else "Could not update root .env."
            raise ProvisionError(
                f"{key.alias}: {detail} Check the alias in LiteLLM before rerunning."
            ) from None
        original = "".join(env.lines)
        print(f"Provisioned {key.alias}.")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "On Windows, restrict the checkout directory and .env with local ACLs before running. "
            "Temporary and replacement files inherit the checkout directory ACL."
        ),
    )
    parser.add_argument("--metrics", action="store_true", help="Also provision LITELLM_METRICS_KEY for Prometheus.")
    parser.add_argument("--env-file", type=Path, default=REPO_ROOT / ".env")
    parser.add_argument("--port", type=int, default=28108, help="Published LiteLLM port on 127.0.0.1.")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    path = args.env_file.resolve()
    try:
        with provisioning_lock(path):
            provision(path, metrics=args.metrics, port=args.port)
    except ProvisionError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, UnicodeError):
        print("Cannot securely read, lock, or write root .env.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Provisioning interrupted. Check LiteLLM aliases before rerunning.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
