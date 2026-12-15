# CP6/CP7 Observability Evidence

- **Collected at (UTC)**: `2026-12-15T19:14:57.552251+00:00`

## 1. Prometheus

| Job | Health | Scrape URL | Last Error |
|---|---|---|---|
| `agent-api` | `down` | `http://agent-api:8000/metrics` | Get "http://agent-api:8000/metrics": dial tcp: lookup agent-api on 127.0.0.11:53: server misbehaving |
| `litellm` | `down` | `http://litellm:4000/metrics/` | Get "http://litellm:4000/metrics/": dial tcp: lookup litellm on 127.0.0.11:53: server misbehaving |
| `mcp-actions` | `up` | `http://mcp-actions:28114/metrics` | — |
| `mcp-data` | `up` | `http://mcp-data:28112/metrics` | — |
| `mcp-knowledge` | `up` | `http://mcp-knowledge:28113/metrics` | — |
| `pipeline` | `down` | `http://pipeline:28116/metrics` | Get "http://pipeline:28116/metrics": dial tcp: lookup pipeline on 127.0.0.11:53: server misbehaving |
| `prometheus` | `up` | `http://localhost:9090/metrics` | — |
| `qdrant` | `up` | `http://qdrant:6333/metrics` | — |
| `research-agent` | `up` | `http://research-agent:8000/metrics` | — |
| `sandbox-runner` | `down` | `http://sandbox-runner:8000/metrics` | Get "http://sandbox-runner:8000/metrics": dial tcp: lookup sandbox-runner on 127.0.0.11:53: server misbehaving |

- **Rule groups loaded**: 2
  - `day28-slo-alerts`: `Availability`, `Latency`, `PipelineStalled`, `PipelineErrors`, `ScrapeDown`
  - `day28-slo-recording`: `day28:agent_availability_1h`, `day28:agent_latency_p95_5m`
- **Active/Pending alerts**: 5
  - `PipelineStalled` (`firing`)
  - `ScrapeDown` (`firing`)
  - `ScrapeDown` (`firing`)
  - `ScrapeDown` (`firing`)
  - `ScrapeDown` (`firing`)

## 2. Grafana

- **Health OK**: `True`
- **Datasources**: [{'name': 'Prometheus', 'type': 'prometheus', 'isDefault': True}]
- **Dashboard `day28-overview` panels**: `14`

## 3. Langfuse

- **Health OK**: `True`
- **Recent traces fetched**: `1`
  - `agent-chat` | `sessionId=smoke-user:smoke-thread` | observations=0
