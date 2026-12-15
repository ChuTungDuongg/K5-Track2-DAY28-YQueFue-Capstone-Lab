"""Collect secret-free CP6/CP7 observability evidence from Prometheus, Grafana, and Langfuse.

Usage:
    python modules/observability/scripts/collect_evidence.py
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
EVIDENCE_DIR = REPO_ROOT / "evidence" / "E-observability"

PROM_URL = os.environ.get("PROMETHEUS_URL", "http://127.0.0.1:28106")
GRAFANA_URL = os.environ.get("GRAFANA_URL", "http://127.0.0.1:28105")
GRAFANA_USER = os.environ.get("GRAFANA_ADMIN_USER", "admin")
GRAFANA_PASS = os.environ.get("GRAFANA_ADMIN_PASSWORD", "admin")
LANGFUSE_URL = os.environ.get("LANGFUSE_URL", "http://127.0.0.1:28109")
LANGFUSE_PK = os.environ.get("LANGFUSE_PUBLIC_KEY", "pk-lf-day28-local")
LANGFUSE_SK = os.environ.get("LANGFUSE_SECRET_KEY", "sk-lf-day28-local")

_SECRET_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]+"),
    re.compile(r"(?i)(basic\s+)[A-Za-z0-9._\-+/=]+"),
    re.compile(r"(?i)((?:api[_-]?key|password|secret|token)\s*[:=]\s*)([^\s,;\"']+)"),
    re.compile(r"(sk-lf-[A-Za-z0-9\-_]+|pk-lf-[A-Za-z0-9\-_]+)"),
]


def redact_secrets(text: str) -> str:
    """Mask Bearer/Basic tokens, passwords, and API keys in strings."""
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 2:
            cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def _basic_auth(user: str, password: str) -> str:
    encoded = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {encoded}"


def _fetch_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return {"ok": True, "status": resp.status, "data": json.loads(resp.read().decode("utf-8"))}
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": redact_secrets(str(exc))}


def collect_prometheus() -> dict[str, Any]:
    targets_res = _fetch_json(f"{PROM_URL}/api/v1/targets")
    rules_res = _fetch_json(f"{PROM_URL}/api/v1/rules")
    alerts_res = _fetch_json(f"{PROM_URL}/api/v1/alerts")

    targets = []
    if targets_res["ok"]:
        for t in targets_res["data"].get("data", {}).get("activeTargets", []):
            targets.append(
                {
                    "job": t.get("labels", {}).get("job"),
                    "scrapeUrl": t.get("scrapeUrl"),
                    "health": t.get("health"),
                    "lastError": redact_secrets(t.get("lastError", "")),
                }
            )

    rule_groups = []
    if rules_res["ok"]:
        for g in rules_res["data"].get("data", {}).get("groups", []):
            rule_groups.append(
                {
                    "name": g.get("name"),
                    "rules": [
                        {
                            "name": r.get("name"),
                            "type": r.get("type"),
                            "state": r.get("state"),
                        }
                        for r in g.get("rules", [])
                    ],
                }
            )

    alerts = []
    if alerts_res["ok"]:
        for a in alerts_res["data"].get("data", {}).get("alerts", []):
            alerts.append(
                {
                    "alertname": a.get("labels", {}).get("alertname"),
                    "state": a.get("state"),
                    "labels": a.get("labels", {}),
                }
            )

    return {
        "targets_ok": targets_res["ok"],
        "targets": targets,
        "rules_ok": rules_res["ok"],
        "rule_groups": rule_groups,
        "alerts_ok": alerts_res["ok"],
        "alerts": alerts,
    }


def collect_grafana() -> dict[str, Any]:
    auth = {"Authorization": _basic_auth(GRAFANA_USER, GRAFANA_PASS)}
    health_res = _fetch_json(f"{GRAFANA_URL}/api/health")
    ds_res = _fetch_json(f"{GRAFANA_URL}/api/datasources", headers=auth)
    dash_res = _fetch_json(f"{GRAFANA_URL}/api/dashboards/uid/day28-overview", headers=auth)

    datasources = []
    if ds_res["ok"] and isinstance(ds_res["data"], list):
        datasources = [
            {"name": d.get("name"), "type": d.get("type"), "isDefault": d.get("isDefault")}
            for d in ds_res["data"]
        ]

    panel_titles = []
    if dash_res["ok"]:
        panels = dash_res["data"].get("dashboard", {}).get("panels", [])
        panel_titles = [p.get("title") for p in panels]

    return {
        "health_ok": health_res["ok"],
        "health": health_res.get("data") if health_res["ok"] else health_res.get("error"),
        "datasources_ok": ds_res["ok"],
        "datasources": datasources,
        "dashboard_ok": dash_res["ok"],
        "panel_count": len(panel_titles),
        "panel_titles": panel_titles,
    }


def collect_langfuse() -> dict[str, Any]:
    health_res = _fetch_json(f"{LANGFUSE_URL}/api/public/health")
    auth = {"Authorization": _basic_auth(LANGFUSE_PK, LANGFUSE_SK)}
    traces_res = _fetch_json(f"{LANGFUSE_URL}/api/public/traces?limit=5", headers=auth)

    recent_traces = []
    if traces_res["ok"]:
        for tr in traces_res["data"].get("data", []):
            obs = tr.get("observations") or []
            recent_traces.append(
                {
                    "id": tr.get("id"),
                    "name": tr.get("name"),
                    "sessionId": tr.get("sessionId"),
                    "observation_count": len(obs) if isinstance(obs, list) else 0,
                }
            )

    return {
        "health_ok": health_res["ok"],
        "health": health_res.get("data") if health_res["ok"] else health_res.get("error"),
        "traces_ok": traces_res["ok"],
        "recent_traces": recent_traces,
        "traces_error": None if traces_res["ok"] else traces_res.get("error"),
    }


def build_markdown(report: dict[str, Any]) -> str:
    prom = report["prometheus"]
    graf = report["grafana"]
    lf = report["langfuse"]

    lines = [
        "# CP6/CP7 Observability Evidence",
        "",
        f"- **Collected at (UTC)**: `{report['collected_at_utc']}`",
        "",
        "## 1. Prometheus",
        "",
        "| Job | Health | Scrape URL | Last Error |",
        "|---|---|---|---|",
    ]
    for t in prom["targets"]:
        lines.append(
            f"| `{t['job']}` | `{t['health']}` | `{t['scrapeUrl']}` | {t['lastError'] or '—'} |"
        )

    lines.extend(["", f"- **Rule groups loaded**: {len(prom['rule_groups'])}"])
    for g in prom["rule_groups"]:
        names = ", ".join(f"`{r['name']}`" for r in g["rules"])
        lines.append(f"  - `{g['name']}`: {names}")

    lines.append(f"- **Active/Pending alerts**: {len(prom['alerts'])}")
    for a in prom["alerts"]:
        lines.append(f"  - `{a['alertname']}` (`{a['state']}`)")

    lines.extend(
        [
            "",
            "## 2. Grafana",
            "",
            f"- **Health OK**: `{graf['health_ok']}`",
            f"- **Datasources**: {graf['datasources']}",
            f"- **Dashboard `day28-overview` panels**: `{graf['panel_count']}`",
            "",
            "## 3. Langfuse",
            "",
            f"- **Health OK**: `{lf['health_ok']}`",
            f"- **Recent traces fetched**: `{len(lf['recent_traces'])}`",
        ]
    )
    for tr in lf["recent_traces"]:
        lines.append(
            f"  - `{tr['name']}` | `sessionId={tr['sessionId']}` | observations={tr['observation_count']}"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "collected_at_utc": datetime.now(timezone.utc).isoformat(),
        "prometheus": collect_prometheus(),
        "grafana": collect_grafana(),
        "langfuse": collect_langfuse(),
    }

    json_path = EVIDENCE_DIR / "cp6-observability-check.json"
    md_path = EVIDENCE_DIR / "cp6-observability-check.md"

    json_text = redact_secrets(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    md_text = redact_secrets(build_markdown(report))

    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")

    print(f"Wrote {json_path.relative_to(REPO_ROOT)}")
    print(f"Wrote {md_path.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
