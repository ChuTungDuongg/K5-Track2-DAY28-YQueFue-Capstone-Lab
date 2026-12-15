import json
import unittest
from pathlib import Path

import yaml

OBS_DIR = Path(__file__).resolve().parent.parent


class TestObservabilityConfig(unittest.TestCase):
    def test_compose_services_ports_and_networks(self) -> None:
        compose = yaml.safe_load((OBS_DIR / "compose.yaml").read_text(encoding="utf-8"))
        self.assertNotIn("networks", compose, "Do not redeclare top-level networks in fragment")

        services = compose["services"]
        expected_services = {
            "clickhouse",
            "redis",
            "langfuse-web",
            "langfuse-worker",
            "prometheus",
            "grafana",
        }
        self.assertEqual(set(services.keys()), expected_services)

        # Verify host port bindings are strictly 127.0.0.1
        expected_ports = {
            "langfuse-web": ["127.0.0.1:28109:3000"],
            "prometheus": ["127.0.0.1:28106:9090"],
            "grafana": ["127.0.0.1:28105:3000"],
        }
        for name, svc in services.items():
            self.assertIn("mem_limit", svc, f"{name} missing mem_limit")
            self.assertIn("healthcheck", svc, f"{name} missing healthcheck")
            if name in expected_ports:
                self.assertEqual(svc.get("ports"), expected_ports[name])
            else:
                self.assertNotIn("ports", svc, f"{name} should not publish host ports")

        # Verify 64-char hex default ENCRYPTION_KEY for Langfuse v3
        for lf_svc in ("langfuse-web", "langfuse-worker"):
            enc = services[lf_svc]["environment"]["ENCRYPTION_KEY"]
            default_hex = enc.split(":-", 1)[1].rstrip("}")
            self.assertEqual(len(default_hex), 64)
            int(default_hex, 16)

    def test_prometheus_targets_and_litellm_path(self) -> None:
        prom = yaml.safe_load(
            (OBS_DIR / "prometheus" / "prometheus.yml").read_text(encoding="utf-8")
        )
        self.assertEqual(prom["global"]["scrape_interval"], "10s")
        self.assertIn("slo.yaml", prom["rule_files"])

        jobs = {job["job_name"]: job for job in prom["scrape_configs"]}
        expected_jobs = {
            "prometheus",
            "agent-api",
            "research-agent",
            "litellm",
            "mcp-data",
            "mcp-knowledge",
            "mcp-actions",
            "pipeline",
            "sandbox-runner",
            "qdrant",
        }
        self.assertEqual(set(jobs.keys()), expected_jobs)
        self.assertEqual(jobs["litellm"]["metrics_path"], "/metrics/")
        self.assertEqual(
            jobs["litellm"]["authorization"]["credentials_file"],
            "/tmp/secrets/litellm_metrics_key",
        )
        self.assertEqual(
            jobs["sandbox-runner"]["authorization"]["credentials_file"],
            "/tmp/secrets/sandbox_token",
        )

    def test_slo_rules_and_no_publish_age_alert(self) -> None:
        slo_text = (OBS_DIR / "prometheus" / "slo.yaml").read_text(encoding="utf-8")
        slo = yaml.safe_load(slo_text)

        records = []
        alerts = []
        for group in slo["groups"]:
            for rule in group["rules"]:
                if "record" in rule:
                    records.append(rule["record"])
                if "alert" in rule:
                    alerts.append(rule["alert"])

        self.assertIn("day28:agent_availability_1h", records)
        self.assertIn("day28:agent_latency_p95_5m", records)
        self.assertEqual(
            set(alerts),
            {"Availability", "Latency", "PipelineStalled", "PipelineErrors", "ScrapeDown"},
        )
        self.assertNotIn("day28_pipeline_published_seconds", slo_text)

    def test_grafana_dashboard_panels_and_labels(self) -> None:
        ds = yaml.safe_load(
            (OBS_DIR / "grafana" / "provisioning" / "datasources" / "prometheus.yaml").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(ds["datasources"][0]["url"], "http://prometheus:9090")

        raw = (
            OBS_DIR / "grafana" / "provisioning" / "dashboards" / "day28-overview.json"
        ).read_text(encoding="utf-8")
        dashboard = json.loads(raw)
        self.assertGreaterEqual(len(dashboard["panels"]), 12)
        for forbidden in ("user_id", "thread_id", "trace_id", "prompt"):
            self.assertNotIn(forbidden, raw)


if __name__ == "__main__":
    unittest.main()
