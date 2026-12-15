import contextlib
import copy
import http.client
import io
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import provision


MASTER_FIXTURE = "sk-test-master-placeholder"


class FakeLiteLLM:
    """Represent the pinned management API responses without connecting to a gateway."""

    def __init__(self):
        self.rows = {}
        self.generated = []
        self.servers = [
            {
                "server_id": alias, "server_name": alias, "allow_all_keys": False,
                "transport": "http", "auth_type": "none", "url": f"http://mcp-{alias}:{port}/mcp",
            }
            for alias, port in (("data", 28112), ("knowledge", 28113), ("actions", 28114))
        ]
        self.fail_after_create = None

    def request(self, endpoint, *, query=None, body=None):
        if endpoint == "/v1/mcp/server":
            return self.servers
        if endpoint == "/key/list":
            hashes = [digest for digest, row in self.rows.items() if row["key_alias"] == query["key_alias"]]
            return {"keys": hashes[:query["size"]], "total_count": len(hashes)}
        if endpoint == "/key/info":
            return {"info": self.rows[query["key"]]}
        if endpoint == "/key/generate":
            self.generated.append(body)
            value = f"sk-test-service-placeholder-{len(self.generated)}"
            digest = provision.token_hash(value)
            row = copy.deepcopy(body) | {"status": "active", "spend": 0.0, "expires": None, "blocked": None}
            row["object_permission"].update(
                object_permission_id="fixture-permission",
                mcp_access_groups=[],
                mcp_tool_permissions=None,
                mcp_toolsets=[],
                mcp_tool_search_enabled=None,
            )
            self.rows[digest] = row
            if self.fail_after_create == body["key_alias"]:
                raise provision.ProvisionError("LiteLLM /key/generate request failed.")
            return {"key": value, "token": digest}
        raise AssertionError(endpoint)


class ProvisionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / ".env"
        self.initial = (
            f"# configure gateway\r\nLITELLM_MASTER_KEY='{MASTER_FIXTURE}' # local\r\n"
            'UNRELATED="retain this"\r\nexport LITELLM_AGENT_KEY="" # empty'
        )
        self.path.write_bytes(self.initial.encode())
        self.api = FakeLiteLLM()
        self.stdout = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.stdout))
        self.enterContext(patch.object(provision, "LiteLLM", return_value=self.api))
        self.enterContext(patch.dict(os.environ, {}, clear=True))

    def run_provision(self):
        provision.provision(self.path)

    def test_server_generated_scoped_keys_and_read_only_rerun(self):
        self.run_provision()
        content = self.path.read_bytes()
        self.assertIn(b'UNRELATED="retain this"\r\n', content)
        self.assertEqual(content.count(b"\n"), content.count(b"\r\n"))
        env = provision.DotEnv(content.decode())
        self.assertNotEqual(env.get(provision.MASTER), env.get("LITELLM_AGENT_KEY"))
        by_alias = {body["key_alias"]: body for body in self.api.generated}
        self.assertEqual(
            [(p["models"], p["object_permission"]["mcp_servers"], p["max_budget"], p["rpm_limit"])
             for p in by_alias.values()],
            [
                (["llm"], ["data", "knowledge", "actions"], 1.0, 60),
                (["llm"], ["knowledge"], 0.5, 30),
                (["embed"], ["no-mcp-servers"], 0.1, 120),
                (["embed"], ["no-mcp-servers"], 0.1, 60),
            ],
        )
        for body in by_alias.values():
            self.assertTrue({"key", "token", "spend", "budget_duration"}.isdisjoint(body))
            expected_routes = ["/v1/chat/completions", "/mcp"] if body["models"] == ["llm"] else ["/v1/embeddings"]
            self.assertEqual(body["allowed_routes"], expected_routes)
        for row in self.api.rows.values():
            row["spend"] = 0.083
        self.run_provision()
        self.assertEqual(len(self.api.generated), 4)
        self.assertTrue(all(row["spend"] == 0.083 for row in self.api.rows.values()))
        self.assertEqual(self.path.read_bytes(), content)
        self.assertNotIn(MASTER_FIXTURE, self.stdout.getvalue())
        self.assertNotIn("sk-test-service", self.stdout.getvalue())

    def test_existing_alias_without_local_plaintext_stops(self):
        self.run_provision()
        self.path.write_bytes(self.initial.encode())
        with self.assertRaisesRegex(provision.ProvisionError, "reconcile"):
            self.run_provision()
        self.assertEqual(len(self.api.generated), 4)
        self.assertEqual(self.path.read_bytes(), self.initial.encode())

    def test_metrics_is_opt_in_and_uses_a_dedicated_read_only_policy(self):
        self.run_provision()
        self.assertNotIn(b"LITELLM_METRICS_KEY", self.path.read_bytes())
        self.assertEqual(len(self.api.generated), 4)
        with (
            patch.object(provision, "REPO_ROOT", self.path.parent),
            patch.object(sys, "argv", ["provision.py", "--metrics"]),
        ):
            self.assertEqual(provision.main(), 0)
            content = self.path.read_bytes()
            self.assertIn(b"LITELLM_METRICS_KEY=", content)
            self.assertEqual(provision.main(), 0)
            self.assertEqual(self.path.read_bytes(), content)
        self.assertEqual(len(self.api.generated), 5)
        self.assertEqual(
            self.api.generated[-1],
            {
                "key_alias": "capstone-prometheus",
                "models": ["no-default-models"],
                "allowed_routes": ["/metrics", "/metrics/"],
                "max_budget": 0.10,
                "rpm_limit": 60,
                "object_permission": {"mcp_servers": ["no-mcp-servers"]},
            },
        )

    def test_metrics_fails_closed_when_model_denial_is_lost(self):
        self.run_provision()
        original_request = self.api.request

        def drop_model_denial(endpoint, **kwargs):
            result = original_request(endpoint, **kwargs)
            if endpoint == "/key/generate":
                self.api.rows[result["token"]]["models"] = []
            return result

        with patch.object(self.api, "request", side_effect=drop_model_denial):
            with self.assertRaisesRegex(provision.ProvisionError, "capstone-prometheus: stored key policy differs"):
                provision.provision(self.path, metrics=True)
        self.assertNotIn(b"LITELLM_METRICS_KEY", self.path.read_bytes())
        with self.assertRaisesRegex(provision.ProvisionError, "reconcile"):
            provision.provision(self.path, metrics=True)
        self.run_provision()
        self.assertEqual(len(self.api.generated), 5)

    def test_policy_drift_including_empty_mcp_scope_stops(self):
        self.run_provision()
        digest = provision.token_hash("sk-test-service-placeholder-3")
        self.api.rows[digest]["object_permission"]["mcp_servers"] = []
        with self.assertRaisesRegex(provision.ProvisionError, "stored key policy differs"):
            self.run_provision()
        self.assertEqual(len(self.api.generated), 4)

    def test_revoked_expired_and_additional_grants_stop(self):
        self.run_provision()
        digest = provision.token_hash("sk-test-service-placeholder-2")
        row = self.api.rows[digest]
        for status in ("revoked", "expired", "deleted"):
            with self.subTest(status=status):
                row["status"] = status
                with self.assertRaisesRegex(provision.ProvisionError, "stored key policy differs"):
                    self.run_provision()
        row["status"] = "active"
        row["object_permission"]["mcp_toolsets"] = ["unexpected"]
        with self.assertRaisesRegex(provision.ProvisionError, "stored key policy differs"):
            self.run_provision()
        self.assertEqual(len(self.api.generated), 4)

    def test_registry_must_be_loaded_and_closed(self):
        self.api.servers[0]["url"] = "http://wrong-upstream.invalid/mcp"
        with self.assertRaisesRegex(provision.ProvisionError, "upstream differs for data"):
            self.run_provision()
        self.api.servers[0]["url"] = "http://mcp-data:28112/mcp"
        self.api.servers[1]["allow_all_keys"] = True
        with self.assertRaisesRegex(provision.ProvisionError, "allow_all_keys"):
            self.run_provision()
        self.api.servers.pop(1)
        with self.assertRaisesRegex(provision.ProvisionError, "server name and ID knowledge"):
            self.run_provision()
        self.assertEqual(self.api.generated, [])

    def test_registry_rejects_missing_or_changed_auth_before_issue_or_verification(self):
        server = self.api.servers[1]
        del server["auth_type"]
        with self.assertRaisesRegex(provision.ProvisionError, "upstream differs for knowledge"):
            self.run_provision()
        self.assertEqual(self.api.generated, [])
        server["auth_type"] = "none"
        self.run_provision()
        for auth in ("true_passthrough", "api_key", None):
            with self.subTest(auth=auth):
                server["auth_type"] = auth
                with self.assertRaisesRegex(provision.ProvisionError, "upstream differs for knowledge"):
                    self.run_provision()
        self.assertNotIn("Verified", self.stdout.getvalue())
        self.assertEqual(len(self.api.generated), 4)

    def test_effective_budget_and_rpm_drift_stop_even_with_matching_nominal_limits(self):
        self.run_provision()
        original = self.path.read_bytes()
        row = next(iter(self.api.rows.values()))
        for metadata in (
            {"temp_budget_increase": 25.0, "temp_budget_expiry": "2099-01-01T00:00:00+00:00"},
            {"rpm_limit_type": "dynamic"},
            "invalid",
        ):
            with self.subTest(metadata=metadata):
                row["metadata"] = metadata
                with self.assertRaisesRegex(provision.ProvisionError, "stored key policy differs"):
                    self.run_provision()
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(len(self.api.generated), 4)
        self.assertNotIn("Verified", self.stdout.getvalue())

    def test_silently_dropped_permission_is_never_published(self):
        original_request = self.api.request

        def drop_permission(endpoint, **kwargs):
            result = original_request(endpoint, **kwargs)
            if endpoint == "/key/generate":
                self.api.rows[result["token"]]["object_permission"]["mcp_servers"] = []
            return result

        with patch.object(self.api, "request", side_effect=drop_permission):
            with self.assertRaisesRegex(provision.ProvisionError, "stored key policy differs"):
                self.run_provision()
        self.assertEqual(self.path.read_bytes(), self.initial.encode())
        self.assertEqual(len(self.api.generated), 1)

    def test_uncertain_create_is_not_retried_and_partial_progress_is_kept(self):
        self.api.fail_after_create = "capstone-research-agent"
        with self.assertRaisesRegex(provision.ProvisionError, "Check the alias"):
            self.run_provision()
        env = provision.DotEnv(self.path.read_bytes().decode())
        self.assertIsNotNone(env.get("LITELLM_AGENT_KEY"))
        self.assertIsNone(env.get("LITELLM_RESEARCH_KEY"))
        with self.assertRaisesRegex(provision.ProvisionError, "reconcile"):
            self.run_provision()
        self.assertEqual(len(self.api.generated), 2)

    def test_changed_env_after_create_cannot_be_overwritten(self):
        original_request = self.api.request

        def edit_env(endpoint, **kwargs):
            result = original_request(endpoint, **kwargs)
            if endpoint == "/key/generate":
                self.path.write_text(self.initial + "\n# concurrent change\n")
            return result

        with patch.object(self.api, "request", side_effect=edit_env):
            with self.assertRaisesRegex(provision.ProvisionError, "changed during provisioning"):
                self.run_provision()
        self.assertIn("# concurrent change", self.path.read_text())
        self.assertEqual(len(self.api.generated), 1)

    def test_duplicate_alias_stops(self):
        policy = provision.KEYS[0].policy() | {"status": "active"}
        self.api.rows = {"a" * 64: policy, "b" * 64: policy}
        with self.assertRaisesRegex(provision.ProvisionError, "zero or one matching key"):
            self.run_provision()
        self.assertEqual(self.api.generated, [])

    def test_env_overrides_duplicates_substitution_and_multiline_are_rejected(self):
        with patch.dict(os.environ, {"LITELLM_AGENT_KEY": "overrides-dotenv"}):
            with self.assertRaisesRegex(provision.ProvisionError, "shell override"):
                self.run_provision()
        variants = [
            ("\nLITELLM_AGENT_KEY=\n", "Duplicate"),
            ("\nLITELLM_PIPELINE_KEY=${OTHER}\n", "must use a literal"),
            ("\nOTHER='\nLITELLM_PIPELINE_KEY=\n'\n", "single-line"),
        ]
        for addition, diagnostic in variants:
            with self.subTest(diagnostic=diagnostic):
                self.path.write_bytes((self.initial + addition).encode())
                with self.assertRaisesRegex(provision.ProvisionError, diagnostic):
                    self.run_provision()
        self.assertEqual(self.api.generated, [])

    def test_cli_acquires_releases_and_respects_exclusive_lock(self):
        with provision.provisioning_lock(self.path):
            with (
                patch.object(provision, "REPO_ROOT", self.path.parent),
                patch.object(sys, "argv", ["provision.py"]),
                contextlib.redirect_stderr(io.StringIO()) as stderr,
            ):
                self.assertEqual(provision.main(), 1)
                self.assertIn("Cannot acquire the .env lock", stderr.getvalue())
            self.assertEqual(self.api.generated, [])
        with (
            patch.object(provision, "REPO_ROOT", self.path.parent),
            patch.object(sys, "argv", ["provision.py"]),
        ):
            self.assertEqual(provision.main(), 0)
            self.assertEqual(provision.main(), 0)
        self.assertEqual(len(self.api.generated), 4)

    @unittest.skipUnless(os.name == "posix", "requires POSIX file modes")
    def test_private_mode_on_read_and_replace(self):
        self.path.chmod(0o644)
        provision.read_env(self.path)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.run_provision()
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)


class ManagementClientTest(unittest.TestCase):
    def test_http_failure_redirect_and_malformed_payloads_are_sanitized(self):
        for status, body in (
            (307, b"redirect"),
            (403, b"sk-test-sensitive-value"),
            (200, b"sk-test-sensitive-value"),
        ):
            with self.subTest(status=status):
                connection = Mock(spec=http.client.HTTPConnection)
                connection.getresponse.return_value = Mock(status=status, **{"read.return_value": body})
                with patch.object(provision.http.client, "HTTPConnection", return_value=connection) as connect:
                    with self.assertRaises(provision.ProvisionError) as raised:
                        provision.LiteLLM(MASTER_FIXTURE).request("/key/generate", body={"models": ["llm"]})
                connect.assert_called_once_with("127.0.0.1", 28108, timeout=10)
                self.assertEqual(connection.request.call_count, 1)
                connection.close.assert_called_once()
                self.assertNotIn("sk-test-sensitive-value", str(raised.exception))
                self.assertNotIn(MASTER_FIXTURE, str(raised.exception))

    def test_info_uses_hash_in_url(self):
        connection = Mock(spec=http.client.HTTPConnection)
        connection.getresponse.return_value = Mock(status=200, **{"read.return_value": b'{"info": {}}'})
        digest = provision.token_hash("sk-test-service-placeholder-1")
        with patch.object(provision.http.client, "HTTPConnection", return_value=connection):
            provision.LiteLLM(MASTER_FIXTURE).request("/key/info", query={"key": digest})
        method, url = connection.request.call_args.args
        self.assertEqual(method, "GET")
        self.assertEqual(url, f"/key/info?key={digest}")


if __name__ == "__main__":
    unittest.main()
