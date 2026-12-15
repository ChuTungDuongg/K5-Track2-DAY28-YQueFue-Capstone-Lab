"""Các bước CDC: bronze -> silver -> contract -> gold -> publish.

Bất biến (giảng viên sẽ thử phá):
- Replay cùng lượt -> bronze không trùng dòng (đọc tiếp từ offset lớn nhất đã lưu), Gold không đổi.
- Vi phạm contract -> Gold giữ nguyên bản đã công bố; sửa nguồn -> công bố lại.
- Xóa dòng nguồn -> biến mất khỏi Silver/Gold.
- Giá trị trả lời = Gold tại gold_version đã công bố (API đọc Gold đúng version trong manifest).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Protocol

import duckdb
import pyarrow as pa

from pipeline.config import SOURCE_TABLES, Settings
from pipeline.contracts import ContractViolation, load_contract, run_contract
from pipeline.storage import Lake

BRONZE = "bronze/cdc"
QUARANTINE_CDC = "quarantine/cdc"
SILVER = {name: f"silver/{name}" for name in SOURCE_TABLES}
GOLD_FACTS = "gold/account_facts"
GOLD_REGION = "gold/region_summary"
MANIFEST = "manifests/latest.json"
STATE_CONTRACT = "state/contract.json"

BRONZE_SCHEMA = pa.schema([
    ("topic", pa.string()), ("offset_id", pa.int64()), ("key_id", pa.string()),
    ("op", pa.string()), ("after_json", pa.string()), ("source_ms", pa.int64()),
])
QUARANTINE_SCHEMA = pa.schema([
    ("topic", pa.string()), ("offset_id", pa.int64()), ("reason", pa.string()),
    ("raw_key", pa.string()), ("raw_value", pa.string()), ("airflow_run_id", pa.string()),
    ("quarantined_at", pa.string()),
])
ID_PREFIX = {"accounts": "C", "orders": "O", "credit_requests": "R"}
VALID_OPS = {"c", "u", "d", "r"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- source
@dataclass
class CdcRecord:
    topic: str
    offset: int
    key: bytes | None
    value: bytes | None


class CdcSource(Protocol):
    def fetch(self, start_offsets: dict[str, int], max_records: int) -> list[CdcRecord]: ...


class KafkaSource:
    """Đọc Kafka bằng assign() với offset tường minh (không dùng consumer group commit):
    offset đã xử lý lấy từ bronze, nên chạy lại không trùng."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def fetch(self, start_offsets: dict[str, int], max_records: int) -> list[CdcRecord]:
        from confluent_kafka import Consumer, KafkaError, TopicPartition

        consumer = Consumer({
            "bootstrap.servers": self.settings.kafka_bootstrap,
            "group.id": "day28-pipeline-bronze",
            "enable.auto.commit": False,
            "enable.partition.eof": True,
            "auto.offset.reset": "earliest",
        })
        records: list[CdcRecord] = []
        try:
            meta = consumer.list_topics(timeout=10)
            assignments = []
            for topic, start in start_offsets.items():
                if topic not in meta.topics:
                    continue  # topic chưa được Debezium tạo
                # Một partition (Debezium mặc định). Thêm partition thì offset phải lưu theo partition.
                _, high = consumer.get_watermark_offsets(TopicPartition(topic, 0), timeout=10)
                if high < start:
                    # Kafka mất dữ liệu/topic bị tạo lại: không âm thầm bỏ qua sự kiện mới.
                    raise RuntimeError(
                        f"Topic {topic} có high watermark {high} < offset đã xử lý {start}: "
                        "topic bị tạo lại. Xem README mục 'Đặt lại CDC'.")
                assignments.append(TopicPartition(topic, 0, start))
            if not assignments:
                return []
            consumer.assign(assignments)
            pending_eof = {tp.topic for tp in assignments}
            deadline = time.monotonic() + self.settings.bronze_poll_seconds
            while pending_eof and len(records) < max_records and time.monotonic() < deadline:
                msg = consumer.poll(0.5)
                if msg is None:
                    continue
                if msg.error():
                    if msg.error().code() == KafkaError._PARTITION_EOF:
                        pending_eof.discard(msg.topic())
                        continue
                    raise RuntimeError(f"Kafka error: {msg.error()}")
                records.append(CdcRecord(msg.topic(), msg.offset(), msg.key(), msg.value()))
        finally:
            consumer.close()
        return records


# --------------------------------------------------------------------------- helpers
def _unwrap(obj: Any) -> Any:
    """Hỗ trợ JSON converter có schema ({schema, payload}) lẫn không schema."""
    if isinstance(obj, dict) and "payload" in obj and "schema" in obj:
        return obj["payload"]
    return obj


def table_of_topic(settings: Settings, topic: str) -> str | None:
    for name in SOURCE_TABLES:
        if settings.topic(name) == topic:
            return name
    return None


def parse_record(settings: Settings, rec: CdcRecord) -> tuple[dict[str, Any] | None, str | None]:
    """Trả (dòng bronze, None) nếu hợp lệ, hoặc (None, lý do) nếu sai envelope."""
    table = table_of_topic(settings, rec.topic)
    if table is None:
        return None, "unknown_topic"
    try:
        key = _unwrap(json.loads(rec.key)) if rec.key else None
    except (ValueError, TypeError):
        return None, "key_not_json"
    key_id = key.get("id") if isinstance(key, dict) else None
    if not isinstance(key_id, str) or not re.fullmatch(rf"{ID_PREFIX[table]}-\d+", key_id):
        return None, "bad_key_id"
    if rec.value is None:  # tombstone sau delete: giữ trong bronze, silver bỏ qua
        return {"topic": rec.topic, "offset_id": rec.offset, "key_id": key_id, "op": "t",
                "after_json": None, "source_ms": None}, None
    try:
        value = _unwrap(json.loads(rec.value))
    except (ValueError, TypeError):
        return None, "value_not_json"
    if not isinstance(value, dict) or value.get("op") not in VALID_OPS:
        return None, "bad_op"
    after = value.get("after")
    if value["op"] != "d":
        if not isinstance(after, dict) or after.get("id") != key_id:
            return None, "after_id_mismatch"
    source = value.get("source") or {}
    source_ms = source.get("ts_ms") if isinstance(source, dict) else None
    return {"topic": rec.topic, "offset_id": rec.offset, "key_id": key_id, "op": value["op"],
            "after_json": json.dumps(after, ensure_ascii=False) if after is not None else None,
            "source_ms": int(source_ms) if source_ms is not None else None}, None


def table_hash(table: pa.Table | None, order_by: str) -> str:
    if table is None or table.num_rows == 0:
        return "empty"
    rows = sorted(table.to_pylist(), key=lambda r: str(r.get(order_by)))
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str,
                                     ensure_ascii=False).encode()).hexdigest()


def _con(**tables: pa.Table | None) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for name, table in tables.items():
        if table is not None:
            con.register(name, table)
    return con


# --------------------------------------------------------------------------- steps
class Lakehouse:
    def __init__(self, settings: Settings, lake: Lake, source: CdcSource | None = None,
                 serving: "ServingWriter | None" = None) -> None:
        self.settings = settings
        self.lake = lake
        self.source = source or KafkaSource(settings)
        self.serving = serving

    # ---- bronze
    def processed_offsets(self) -> dict[str, int]:
        """Offset kế tiếp cần đọc cho mỗi topic = max(offset trong bronze ∪ quarantine) + 1."""
        nxt = {self.settings.topic(t): 0 for t in SOURCE_TABLES}
        for path in (BRONZE, QUARANTINE_CDC):
            tbl = self.lake.read(path)
            if tbl is None or tbl.num_rows == 0:
                continue
            for topic, max_off in _con(t=tbl).execute(
                    "SELECT topic, max(offset_id) FROM t GROUP BY topic").fetchall():
                if topic in nxt:
                    nxt[topic] = max(nxt[topic], int(max_off) + 1)
        return nxt

    def bronze(self, run_id: str) -> dict[str, Any]:
        start = self.processed_offsets()
        records = self.source.fetch(start, self.settings.bronze_max_records)
        good, bad = [], []
        for rec in records:
            if rec.offset < start.get(rec.topic, 0):
                continue  # phòng thủ: không bao giờ nạp lại offset cũ
            row, reason = parse_record(self.settings, rec)
            if row is not None:
                good.append(row)
            else:
                bad.append({"topic": rec.topic, "offset_id": rec.offset, "reason": reason,
                            "raw_key": (rec.key or b"").decode("utf-8", "replace")[:2000],
                            "raw_value": (rec.value or b"").decode("utf-8", "replace")[:8000],
                            "airflow_run_id": run_id, "quarantined_at": utcnow().isoformat()})
        if bad:
            self.lake.append(QUARANTINE_CDC, pa.Table.from_pylist(bad, schema=QUARANTINE_SCHEMA))
        if not good:
            return {"changed": False, "rows": 0, "quarantined": len(bad),
                    "outputs": {BRONZE: 0}}
        version = self.lake.append(BRONZE, pa.Table.from_pylist(good, schema=BRONZE_SCHEMA))
        return {"changed": True, "rows": len(good), "quarantined": len(bad),
                "bronze_version": version, "outputs": {BRONZE: len(good)}}

    # ---- silver
    SILVER_SQL = {
        "accounts": """
            SELECT key_id AS id,
                   json_extract_string(after_json, '$.display_name') AS display_name,
                   json_extract_string(after_json, '$.region') AS region,
                   json_extract_string(after_json, '$.segment') AS segment,
                   json_extract_string(after_json, '$.status') AS status,
                   TRY_CAST(json_extract(after_json, '$.credit_vnd') AS BIGINT) AS credit_vnd,
                   json_extract_string(after_json, '$.updated_at') AS updated_at,
                   offset_id AS source_offset
            FROM latest""",
        "orders": """
            SELECT key_id AS id,
                   json_extract_string(after_json, '$.account_id') AS account_id,
                   TRY_CAST(json_extract(after_json, '$.amount_vnd') AS BIGINT) AS amount_vnd,
                   json_extract_string(after_json, '$.status') AS status,
                   json_extract_string(after_json, '$.updated_at') AS updated_at,
                   offset_id AS source_offset
            FROM latest""",
        "credit_requests": """
            SELECT key_id AS id,
                   json_extract_string(after_json, '$.account_id') AS account_id,
                   TRY_CAST(json_extract(after_json, '$.requested_vnd') AS BIGINT) AS requested_vnd,
                   json_extract_string(after_json, '$.reason') AS reason,
                   json_extract_string(after_json, '$.status') AS status,
                   json_extract_string(after_json, '$.idempotency_key') AS idempotency_key,
                   json_extract_string(after_json, '$.updated_at') AS updated_at,
                   offset_id AS source_offset
            FROM latest""",
    }

    def silver(self, run_id: str) -> dict[str, Any]:
        bronze = self.lake.read(BRONZE)
        if bronze is None:
            raise RuntimeError("bronze/cdc chưa có dữ liệu: chạy bước bronze trước")
        con = _con(bronze=bronze)
        outputs, versions, changed = {}, {}, False
        for name in SOURCE_TABLES:
            topic = self.settings.topic(name).replace("'", "''")
            con.execute(f"""
                CREATE OR REPLACE TEMP VIEW latest AS
                SELECT * FROM (
                    SELECT *, row_number() OVER (PARTITION BY key_id ORDER BY offset_id DESC) AS rn
                    FROM bronze WHERE topic = '{topic}' AND op <> 't'
                ) WHERE rn = 1 AND op IN ('c', 'u', 'r')
            """)
            table = con.execute(self.SILVER_SQL[name]).arrow()
            # Bỏ cột kỹ thuật khỏi hash để replay không đổi nội dung.
            content = table.drop_columns(["source_offset"])
            current = self.lake.read(SILVER[name])
            if current is None or table_hash(current.drop_columns(["source_offset"]), "id") \
                    != table_hash(content, "id"):
                versions[name] = self.lake.overwrite(SILVER[name], table)
                changed = True
            else:
                versions[name] = self.lake.version(SILVER[name])
            outputs[SILVER[name]] = table.num_rows
        return {"changed": changed, "silver_versions": versions, "outputs": outputs}

    # ---- contract
    def _silver_tables(self) -> dict[str, pa.Table]:
        tables = {}
        for name, path in SILVER.items():
            tbl = self.lake.read(path)
            if tbl is None:
                raise RuntimeError(f"{path} chưa có: chạy bước silver trước")
            tables[name] = tbl
        return tables

    def _silver_versions(self) -> dict[str, int | None]:
        return {name: self.lake.version(path) for name, path in SILVER.items()}

    def contract(self, run_id: str) -> dict[str, Any]:
        contract = load_contract(self.settings.contracts_dir / "silver.yaml")
        con = _con(**self._silver_tables())
        result = run_contract(contract, con)
        now = utcnow()
        report = {**result.report(), "airflow_run_id": run_id, "checked_at": now.isoformat(),
                  "silver_versions": self._silver_versions()}
        report_key = f"contracts/silver/{now:%Y%m%d}/{now:%H%M%S%f}-{run_id[:40]}.json"
        quarantine_key = None
        if not result.ok:
            samples = {}
            by_name = {c["name"]: c for d in contract["datasets"] for c in d.get("checks", [])}
            for failed in result.failed:
                q_sql = by_name.get(failed["check"], {}).get("quarantine_sql")
                if q_sql:
                    samples[failed["check"]] = con.execute(q_sql + " LIMIT 100").arrow().to_pylist()
            quarantine_key = f"quarantine/silver/{now:%Y%m%d}/{now:%H%M%S%f}-{run_id[:40]}.json"
            self.lake.write_json(quarantine_key, {"airflow_run_id": run_id, "failed": result.failed,
                                                  "rows": samples, "at": now.isoformat()})
            report["quarantine_key"] = quarantine_key
        self.lake.write_json(report_key, report)
        self.lake.write_json(STATE_CONTRACT, {"ok": result.ok, "silver_versions": report["silver_versions"],
                                              "checked_at": now.isoformat(), "report_key": report_key})
        if not result.ok:
            raise ContractViolation(
                f"Silver vi phạm {len(result.failed)} kiểm tra: "
                + ", ".join(c["check"] for c in result.failed), result.failed, report_key)
        return {"changed": True, "ok": True, "checks": len(result.checks), "report_key": report_key,
                "outputs": {}}

    # ---- gold
    GOLD_FACTS_SQL = """
        WITH o AS (
            SELECT account_id,
                   count(*) FILTER (WHERE status IN ('confirmed', 'paid')) AS confirmed_orders,
                   coalesce(sum(amount_vnd) FILTER (WHERE status IN ('confirmed', 'paid')), 0) AS confirmed_total_vnd,
                   count(*) FILTER (WHERE status = 'paid') AS paid_orders
            FROM orders GROUP BY account_id),
        r AS (SELECT account_id, count(*) FILTER (WHERE status = 'submitted') AS open_requests
              FROM credit_requests GROUP BY account_id)
        SELECT a.id AS account_id, a.display_name, a.region, a.segment, a.status, a.credit_vnd,
               CAST(coalesce(o.confirmed_orders, 0) AS BIGINT) AS confirmed_orders,
               CAST(coalesce(o.confirmed_total_vnd, 0) AS BIGINT) AS confirmed_total_vnd,
               CAST(coalesce(o.paid_orders, 0) AS BIGINT) AS paid_orders,
               CAST(coalesce(r.open_requests, 0) AS BIGINT) AS open_requests
        FROM accounts a LEFT JOIN o ON o.account_id = a.id LEFT JOIN r ON r.account_id = a.id
        ORDER BY a.id"""
    GOLD_REGION_SQL = """
        SELECT region, count(*) AS accounts,
               CAST(sum(credit_vnd) AS BIGINT) AS total_credit_vnd,
               CAST(sum(confirmed_orders) AS BIGINT) AS confirmed_orders,
               CAST(sum(confirmed_total_vnd) AS BIGINT) AS confirmed_total_vnd,
               CAST(sum(open_requests) AS BIGINT) AS open_requests
        FROM facts GROUP BY region ORDER BY region"""

    def gold(self, run_id: str) -> dict[str, Any]:
        state = self.lake.read_json(STATE_CONTRACT) or {}
        if not state.get("ok") or state.get("silver_versions") != self._silver_versions():
            raise ContractViolation(
                "Silver hiện tại chưa qua contract (hoặc đã đổi sau lần kiểm): không tính Gold",
                [{"check": "contract_gate", "violations": 1}])
        con = _con(**self._silver_tables())
        facts = con.execute(self.GOLD_FACTS_SQL).arrow()
        con.register("facts", facts)
        region = con.execute(self.GOLD_REGION_SQL).arrow()
        changed = False
        for path, table, key in ((GOLD_FACTS, facts, "account_id"), (GOLD_REGION, region, "region")):
            if table_hash(self.lake.read(path), key) != table_hash(table, key):
                self.lake.overwrite(path, table)
                changed = True
        return {"changed": changed, "gold_version": self.lake.version(GOLD_FACTS),
                "region_version": self.lake.version(GOLD_REGION),
                "outputs": {GOLD_FACTS: facts.num_rows, GOLD_REGION: region.num_rows}}

    # ---- publish
    def publish(self, run_id: str) -> dict[str, Any]:
        version = self.lake.version(GOLD_FACTS)
        if version is None:
            raise RuntimeError("Chưa có Gold để công bố")
        manifest = self.lake.read_json(MANIFEST) or {}
        facts = self.lake.read(GOLD_FACTS, version)
        now = utcnow()
        if manifest.get("gold_version") == version and manifest.get("serving_synced"):
            return {"changed": False, "gold_version": version, "outputs": {}}
        if self.serving is None:
            raise RuntimeError("SERVING_DSN chưa cấu hình: không thể công bố serving.account_features")
        self.serving.publish(facts.to_pylist(), version, now)
        bronze = self.lake.read(BRONZE)
        max_ms = None
        if bronze is not None and bronze.num_rows:
            max_ms = _con(b=bronze).execute("SELECT max(source_ms) FROM b").fetchone()[0]
        cdc_delay = round(now.timestamp() - max_ms / 1000, 3) if max_ms else None
        new_manifest = {
            "gold_version": version,
            "region_version": self.lake.version(GOLD_REGION),
            "published_at": now.isoformat(),
            "published_ts": now.timestamp(),
            "cdc_delay_seconds": cdc_delay,
            "rows": facts.num_rows,
            "airflow_run_id": run_id,
            "serving_synced": True,
            "definition": "confirmed_total_vnd = tổng amount_vnd của đơn status IN (confirmed, paid)",
        }
        self.lake.write_json(MANIFEST, new_manifest)
        self.lake.write_json(f"manifests/history/{now:%Y%m%dT%H%M%S%f}-v{version}.json", new_manifest)
        return {"changed": True, **new_manifest, "outputs": {"serving.account_features": facts.num_rows}}

    # ---- đọc
    def publication(self) -> dict[str, Any] | None:
        return self.lake.read_json(MANIFEST)

    def published_facts(self) -> tuple[dict[str, Any], pa.Table] | None:
        manifest = self.publication()
        if not manifest:
            return None
        return manifest, self.lake.read(GOLD_FACTS, manifest["gold_version"])

    def published_region(self) -> tuple[dict[str, Any], pa.Table] | None:
        manifest = self.publication()
        if not manifest or manifest.get("region_version") is None:
            return None
        return manifest, self.lake.read(GOLD_REGION, manifest["region_version"])


class ServingWriter(Protocol):
    def publish(self, rows: Iterable[dict[str, Any]], gold_version: int, published_at: datetime) -> None: ...


class PostgresServingWriter:
    """Upsert serving.account_features trong MỘT transaction (role ingest)."""

    COLUMNS = ["account_id", "display_name", "region", "segment", "status", "credit_vnd",
               "confirmed_orders", "confirmed_total_vnd", "open_requests"]

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def publish(self, rows: Iterable[dict[str, Any]], gold_version: int, published_at: datetime) -> None:
        import psycopg

        rows = list(rows)
        cols = self.COLUMNS + ["gold_version", "published_at"]
        values = [tuple(r[c] for c in self.COLUMNS) + (gold_version, published_at) for r in rows]
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols[1:])
        with psycopg.connect(self.dsn, connect_timeout=10) as conn:
            with conn.transaction(), conn.cursor() as cur:
                cur.executemany(
                    f"INSERT INTO serving.account_features ({', '.join(cols)}) "
                    f"VALUES ({', '.join(['%s'] * len(cols))}) "
                    f"ON CONFLICT (account_id) DO UPDATE SET {updates}", values)
                # Khách đã bị xóa ở nguồn phải biến mất khỏi serving.
                cur.execute("DELETE FROM serving.account_features WHERE NOT (account_id = ANY(%s))",
                            ([r["account_id"] for r in rows],))
