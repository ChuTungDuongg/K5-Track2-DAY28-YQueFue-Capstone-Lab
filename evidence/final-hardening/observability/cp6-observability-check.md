# CP6/CP7 Observability Evidence

- **Collected at (UTC)**: `2026-12-15T20:21:33.183506+00:00`

## 1. Prometheus

| Job | Health | Scrape URL | Last Error |
|---|---|---|---|
| `agent-api` | `up` | `http://agent-api:8000/metrics` | — |
| `litellm` | `up` | `http://litellm:4000/metrics/` | — |
| `mcp-actions` | `up` | `http://mcp-actions:28114/metrics` | — |
| `mcp-data` | `up` | `http://mcp-data:28112/metrics` | — |
| `mcp-knowledge` | `up` | `http://mcp-knowledge:28113/metrics` | — |
| `pipeline` | `up` | `http://pipeline:28116/metrics` | — |
| `prometheus` | `up` | `http://localhost:9090/metrics` | — |
| `qdrant` | `up` | `http://qdrant:6333/metrics` | — |
| `research-agent` | `up` | `http://research-agent:8000/metrics` | — |
| `sandbox-runner` | `up` | `http://sandbox-runner:8000/metrics` | — |

- **Rule groups loaded**: 2
  - `day28-slo-alerts`: `Availability`, `Latency`, `PipelineStalled`, `PipelineErrors`, `ScrapeDown`
  - `day28-slo-recording`: `day28:agent_availability_1h`, `day28:agent_latency_p95_5m`
- **Active/Pending alerts**: 0

## 2. Grafana

- **Health OK**: `True`
- **Datasources**: [{'name': 'Prometheus', 'type': 'prometheus', 'isDefault': True}]
- **Dashboard `day28-overview` panels**: `14`
- **Panels with finite live samples**: `14`

## 3. Langfuse

- **Health OK**: `True`
- **Recent traces fetched**: `5`
  - `agent-chat` | `session_hash=5260dca0ed43` | observations=4
  - `agent-chat` | `session_hash=0e204a2a8120` | observations=4
  - `agent-chat` | `session_hash=b7008875f162` | observations=4
  - `agent-chat` | `session_hash=4e66f75be4ff` | observations=4
  - `agent-chat` | `session_hash=ef527b785c3d` | observations=6
