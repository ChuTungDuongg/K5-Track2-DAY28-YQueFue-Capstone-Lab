"""Read aggregate counters from the isolated LiteLLM instance."""

from collections import Counter
from pathlib import Path
import re
import subprocess
from urllib.request import ProxyHandler, Request, build_opener


ALIASES = {"capstone-agent-api", "capstone-research-agent"}
COUNTERS = {
    "litellm_deployment_total_requests_total": "requests",
    "litellm_proxy_failed_requests_metric_total": "proxy_failures",
    "litellm_input_tokens_metric_total": "input_tokens",
    "litellm_output_tokens_metric_total": "output_tokens",
    "litellm_total_tokens_metric_total": "total_tokens",
    "litellm_spend_metric_total": "gateway_cost_usd",
}
SAMPLE = re.compile(r'^(\w+)\{([^}]+)\}\s+([0-9.eE+-]+)(?:\s|$)')
LABEL = re.compile(r'(\w+)="([^"]*)"')
ROOT = Path(__file__).resolve().parents[1]


class FinOps:
    def __init__(self, project, *, enabled=False):
        self.gateway = None
        self.unavailable_reason = "requires an isolated acceptance project"
        if not enabled or not re.fullmatch(r"day28-acceptance(?:-[a-z0-9]+)*", project):
            return
        self.unavailable_reason = "isolated gateway or scoped metrics key unavailable"
        try:
            args = ["docker", "ps", "--filter", f"label=com.docker.compose.project={project}",
                    "--filter", "label=com.docker.compose.service=litellm", "--format", "{{.ID}}"]
            gateway, = subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=10).split()
            binding = subprocess.check_output(
                ["docker", "port", gateway, "4000/tcp"], text=True,
                stderr=subprocess.DEVNULL, timeout=10,
            ).strip()
            if not re.fullmatch(r"127\.0\.0\.1:\d+", binding):
                return
            env = dict(line.split("=", 1) for line in (ROOT / f".env.{project}").read_text(
                encoding="utf-8",
            ).splitlines() if "=" in line and not line.lstrip().startswith("#"))
            self.gateway = Request(f"http://{binding}/metrics/", headers={
                "Authorization": "Bearer " + env["LITELLM_METRICS_KEY"],
            })
        except (OSError, KeyError, ValueError, subprocess.SubprocessError):
            return

    def snapshot(self):
        if self.gateway is None:
            return None
        try:
            with build_opener(ProxyHandler({})).open(self.gateway, timeout=5) as response:
                data = response.read().decode("utf-8")
            counts = Counter()
            providers = set()
            for line in data.splitlines():
                match = SAMPLE.match(line)
                if not match or match[1] not in COUNTERS:
                    continue
                labels = dict(LABEL.findall(match[2]))
                if labels.get("api_key_alias") not in ALIASES:
                    continue
                counter = COUNTERS[match[1]]
                provider = labels.get("api_provider", "")
                if counter != "proxy_failures" and (
                    labels.get("model_group", "llm") != "llm"
                    or not labels.get("model_id")
                    or not provider
                    or provider.casefold() == "none"
                ):
                    continue
                counts[counter] += float(match[3])
                if counter == "requests" and re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", provider):
                    providers.add(provider)
            return counts, providers
        except (OSError, ValueError):
            return None

    def report(self, case_id, before):
        if self.gateway is None:
            print(f"FINOPS {case_id} counters=unavailable ({self.unavailable_reason})")
            return
        after = self.snapshot()
        if before is None or after is None or any(after[0][key] < value for key, value in before[0].items()):
            print(f"FINOPS {case_id} counters=unavailable")
            return
        counts = after[0] - before[0]
        parts = [f"{key}={int(counts[key])}" if key in after[0] else f"{key}=unavailable" for key in (
            "requests", "input_tokens", "output_tokens", "total_tokens", "proxy_failures",
        )]
        cost = counts["gateway_cost_usd"]
        parts.append(f"gateway_cost_usd={cost:.8f}" if cost else "gateway_cost_usd=unavailable")
        parts.append("provider=" + (",".join(sorted(after[1])) or "unavailable"))
        print(f"FINOPS {case_id} " + " ".join(parts))
