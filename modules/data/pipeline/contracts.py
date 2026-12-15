"""Chạy data contract YAML (kiểu ODCS) trên view DuckDB.

Mỗi `checks[*].sql` trả về MỘT số = số dòng vi phạm (0 = đạt) -> vi phạm thì cả lô bị chặn (422).
Mỗi `row_checks[*].sql` trả về danh sách `doc_id` vi phạm -> chỉ các dòng đó bị cách ly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import yaml


class ContractViolation(Exception):
    """Vi phạm hợp đồng: API trả 422, Airflow không retry."""

    def __init__(self, message: str, failed: list[dict[str, Any]], report_key: str | None = None):
        super().__init__(message)
        self.message = message
        self.failed = failed
        self.report_key = report_key


@dataclass
class ContractResult:
    contract_id: str
    checks: list[dict[str, Any]] = field(default_factory=list)
    row_violations: dict[str, list[str]] = field(default_factory=dict)  # doc_id -> [lý do]

    @property
    def failed(self) -> list[dict[str, Any]]:
        return [c for c in self.checks if c["violations"] > 0]

    @property
    def ok(self) -> bool:
        return not self.failed

    def report(self) -> dict[str, Any]:
        return {
            "contract": self.contract_id,
            "ok": self.ok,
            "checks_total": len(self.checks),
            "checks_failed": len(self.failed),
            "checks": self.checks,
            "row_violations": self.row_violations,
        }


def load_contract(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def run_contract(contract: dict[str, Any], con: duckdb.DuckDBPyConnection) -> ContractResult:
    result = ContractResult(contract_id=contract.get("id", "contract"))
    for dataset in contract.get("datasets", []):
        name = dataset["name"]
        for check in dataset.get("checks", []):
            try:
                row = con.execute(check["sql"]).fetchone()
                violations = int(row[0] or 0) if row else 0
                error = None
            except duckdb.Error as exc:  # SQL lỗi (vd. bảng rỗng không có cột) = vi phạm
                violations, error = 1, f"{type(exc).__name__}: {exc}"[:300]
            item = {"dataset": name, "check": check["name"], "violations": violations,
                    "description": check.get("description", "")}
            if error:
                item["error"] = error
            result.checks.append(item)
        for check in dataset.get("row_checks", []):
            try:
                ids = [r[0] for r in con.execute(check["sql"]).fetchall()]
                error = None
            except duckdb.Error as exc:
                ids, error = [], f"{type(exc).__name__}: {exc}"[:300]
            for doc_id in ids:
                result.row_violations.setdefault(str(doc_id), []).append(check["name"])
            item = {"dataset": name, "check": check["name"], "violations": 0,
                    "rows_quarantined": len(ids), "description": check.get("description", ""),
                    "row_level": True}
            if error:  # check hỏng thì chặn cả lô, không âm thầm bỏ qua
                item["violations"] = 1
                item["error"] = error
            result.checks.append(item)
    return result
