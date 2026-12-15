"""API pipeline (cổng 28116, bearer PIPELINE_TOKEN) theo docs/API-SPEC.md.

    POST /steps/{bronze|silver|contract|gold|publish|docs_bronze|docs_silver|docs_contract|docs_embed}
         body {"airflow_run_id": "...", "corpus": "policies|legal|legal_test"}  (corpus chỉ cho docs_*)
    GET  /publication, /facts/{account_id}, /gold/region_summary, /tables, /lineage/events?limit=
    GET  /legal/versions?corpus=legal, POST /legal/rollback, POST /legal/unpin
    GET  /health, /metrics (không cần token)
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from pipeline import metrics
from pipeline.config import Settings
from pipeline.contracts import ContractViolation
from pipeline.documents import DocumentFlow
from pipeline.lakehouse import (BRONZE, GOLD_FACTS, GOLD_REGION, QUARANTINE_CDC, SILVER,
                                Lakehouse, PostgresServingWriter)
from pipeline.lineage import LineageRun, recent_events
from pipeline.storage import Lake

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("pipeline")

CDC_STEPS = ["bronze", "silver", "contract", "gold", "publish"]
DOC_STEPS = ["docs_bronze", "docs_silver", "docs_contract", "docs_embed"]
RUN_ID_RE = re.compile(r"^[A-Za-z0-9_.:+\-T]{1,250}$")
ACCOUNT_RE = re.compile(r"^C-\d+$")


class StepBody(BaseModel):
    airflow_run_id: str = Field(min_length=1, max_length=250)
    corpus: str = "policies"


class RollbackBody(BaseModel):
    corpus: str = "legal"
    index_version: str = Field(pattern=r"^v[0-9a-f]{12}$")


class CorpusBody(BaseModel):
    corpus: str = "legal"


def create_app(settings: Settings | None = None, *, lake: Lake | None = None,
               lakehouse: Lakehouse | None = None, docs: DocumentFlow | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    lake = lake or Lake.from_settings(settings)
    if lakehouse is None:
        serving = PostgresServingWriter(settings.serving_dsn) if settings.serving_dsn else None
        lakehouse = Lakehouse(settings, lake, serving=serving)
    if docs is None:
        from pipeline.vectors import LiteLLMEmbedder, make_qdrant
        docs = DocumentFlow(settings, lake, LiteLLMEmbedder(settings), make_qdrant(settings))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        refresh_gauges()
        yield

    app = FastAPI(title="day28-pipeline", version="1.0.0", lifespan=lifespan)

    def require_token(request: Request) -> None:
        expected = settings.pipeline_token
        header = request.headers.get("authorization", "")
        given = header[7:] if header.lower().startswith("bearer ") else ""
        if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
            raise HTTPException(status_code=401, detail="unauthorized")

    def corpus_of(name: str):
        corpus = settings.corpora.get(name)
        if corpus is None:
            raise HTTPException(status_code=400, detail=f"corpus không hợp lệ: {sorted(settings.corpora)}")
        return corpus

    def run_step(step: str, run_id: str, fn: Callable[[], dict[str, Any]],
                 inputs: list[str], outputs: list[str], metric_step: str | None = None) -> JSONResponse:
        metric_step = metric_step or step
        lineage = LineageRun(lake, step, run_id, inputs, outputs)
        started = time.monotonic()
        try:
            lineage.start()
            result = fn()
            rows = result.pop("outputs", {}) or {}
            lineage.outputs = sorted(set(outputs) | set(rows))
            lineage.complete(rows)
            metrics.STEPS_TOTAL.labels(metric_step, "ok").inc()
            return JSONResponse({"step": step, "airflow_run_id": run_id, **result, "row_counts": rows})
        except ContractViolation as exc:
            lineage.fail(exc.message)
            metrics.STEPS_TOTAL.labels(metric_step, "failed").inc()
            metrics.CONTRACT_FAILURES.labels(step).inc(max(1, len(exc.failed)))
            log.warning("contract violation step=%s run=%s: %s", step, run_id, exc.message)
            return JSONResponse(status_code=422, content={
                "step": step, "airflow_run_id": run_id, "changed": False, "message": exc.message,
                "failed": exc.failed, "report_key": exc.report_key})
        except Exception as exc:  # lỗi kỹ thuật: 500, Airflow được retry
            lineage.fail(f"{type(exc).__name__}: {exc}")
            metrics.STEPS_TOTAL.labels(metric_step, "error").inc()
            log.exception("step error step=%s run=%s", step, run_id)
            return JSONResponse(status_code=500, content={
                "step": step, "airflow_run_id": run_id, "changed": False,
                "message": f"{type(exc).__name__}: {str(exc)[:500]}"})
        finally:
            metrics.STEP_SECONDS.labels(metric_step).observe(time.monotonic() - started)

    def refresh_gauges() -> None:
        try:
            manifest = lakehouse.publication()
        except Exception:  # MinIO chưa sẵn sàng lúc khởi động
            return
        if manifest:
            metrics.GOLD_VERSION.set(manifest["gold_version"])
            metrics.PUBLISHED_SECONDS.set(manifest.get("published_ts") or 0)
            if manifest.get("cdc_delay_seconds") is not None:
                metrics.CDC_DELAY.set(manifest["cdc_delay_seconds"])

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/metrics")
    def prom() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/steps/{step}", dependencies=[Depends(require_token)])
    def steps(step: str, body: StepBody) -> JSONResponse:
        if not RUN_ID_RE.match(body.airflow_run_id):
            raise HTTPException(status_code=400, detail="airflow_run_id không hợp lệ")
        run_id = body.airflow_run_id
        if step in CDC_STEPS:
            io = {
                "bronze": ([f"kafka://{settings.topic(t)}" for t in SILVER], [BRONZE, QUARANTINE_CDC]),
                "silver": ([BRONZE], list(SILVER.values())),
                "contract": (list(SILVER.values()), ["contracts/silver"]),
                "gold": (list(SILVER.values()), [GOLD_FACTS, GOLD_REGION]),
                "publish": ([GOLD_FACTS], ["serving.account_features", "manifests/latest.json"]),
            }[step]
            resp = run_step(step, run_id, lambda: getattr(lakehouse, step)(run_id), *io)
            if step == "publish":
                refresh_gauges()
            return resp
        if step in DOC_STEPS:
            corpus = corpus_of(body.corpus)
            flow = docs
            prefix = flow._prefix(corpus)
            io = {
                "docs_bronze": ([f"file://{corpus.source.name}"], [f"bronze/{prefix}"]),
                "docs_silver": ([f"bronze/{prefix}"], [f"silver/{prefix}"]),
                "docs_contract": ([f"silver/{prefix}"], [f"contracts/{corpus.name}"]),
                "docs_embed": ([f"silver/{prefix}"], [f"qdrant/{corpus.collection}"]),
            }[step]
            # Nhãn metric chỉ là tên bước (tập hữu hạn); corpus nằm trong lineage.
            return run_step(f"{step}" if corpus.name == "policies" else f"{step}.{corpus.name}",
                            run_id, lambda: getattr(flow, step)(corpus, run_id), *io,
                            metric_step=step)
        raise HTTPException(status_code=404, detail=f"bước không tồn tại: {step}")

    @app.get("/publication", dependencies=[Depends(require_token)])
    def publication() -> dict[str, Any]:
        manifest = lakehouse.publication()
        if not manifest:
            raise HTTPException(status_code=503, detail="Gold chưa được công bố")
        return manifest

    @app.get("/facts/{account_id}", dependencies=[Depends(require_token)])
    def facts(account_id: str) -> dict[str, Any]:
        if not ACCOUNT_RE.match(account_id):
            raise HTTPException(status_code=400, detail="account_id phải dạng C-<số>")
        published = lakehouse.published_facts()
        if published is None:
            raise HTTPException(status_code=503, detail="Gold chưa được công bố")
        manifest, table = published
        rows = [r for r in table.to_pylist() if r["account_id"] == account_id]
        if not rows:
            raise HTTPException(status_code=404, detail=f"Không có {account_id} trong Gold đã công bố")
        return {**rows[0], "gold_version": manifest["gold_version"],
                "published_at": manifest["published_at"]}

    @app.get("/gold/region_summary", dependencies=[Depends(require_token)])
    def region_summary() -> dict[str, Any]:
        published = lakehouse.published_region()
        if published is None:
            raise HTTPException(status_code=503, detail="Gold chưa được công bố")
        manifest, table = published
        return {"gold_version": manifest["gold_version"], "region_version": manifest["region_version"],
                "published_at": manifest["published_at"], "rows": table.to_pylist()}

    @app.get("/tables", dependencies=[Depends(require_token)])
    def tables() -> dict[str, Any]:
        paths = [BRONZE, QUARANTINE_CDC, *SILVER.values(), GOLD_FACTS, GOLD_REGION]
        for corpus in settings.corpora.values():
            prefix = docs._prefix(corpus)
            paths += [f"bronze/{prefix}", f"silver/{prefix}"]
        out = []
        for path in paths:
            version = lake.version(path)
            table = lake.read(path) if version is not None else None
            out.append({"name": path, "version": version,
                        "rows": table.num_rows if table is not None else 0})
        manifest = lakehouse.publication() or {}
        return {"tables": out, "gold_version": manifest.get("gold_version"),
                "published_at": manifest.get("published_at")}

    @app.get("/lineage/events", dependencies=[Depends(require_token)])
    def lineage_events(limit: int = 10) -> dict[str, Any]:
        if limit < 1 or limit > 100:
            raise HTTPException(status_code=400, detail="limit phải trong 1..100")
        return {"events": recent_events(lake, limit)}

    @app.get("/legal/versions", dependencies=[Depends(require_token)])
    def legal_versions(corpus: str = "legal") -> dict[str, Any]:
        c = corpus_of(corpus)
        if c.kind != "legal":
            raise HTTPException(status_code=400, detail="chỉ áp dụng cho kho pháp luật")
        return docs.legal_versions(c)

    @app.post("/legal/rollback", dependencies=[Depends(require_token)])
    def legal_rollback(body: RollbackBody) -> dict[str, Any]:
        c = corpus_of(body.corpus)
        try:
            return docs.rollback(c, body.index_version)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/legal/unpin", dependencies=[Depends(require_token)])
    def legal_unpin(body: CorpusBody) -> dict[str, Any]:
        return docs.unpin(corpus_of(body.corpus))

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host="0.0.0.0", port=int(os.getenv("PORT", "28116")),
                log_level="info", access_log=False)


if __name__ == "__main__":
    main()
