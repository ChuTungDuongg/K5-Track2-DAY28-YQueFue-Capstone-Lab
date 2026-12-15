"""Bộ sinh dữ liệu xác định cho CRM/ERP và tài liệu chính sách.

Cùng --seed -> cùng bytes (kiểm bằng sha256 in ra cuối). Không phụ thuộc thời gian chạy.

    python modules/data/seed/generate.py --seed 28
    python modules/data/seed/generate.py --seed 28 --check   # chỉ kiểm, không ghi

Đầu ra:
    modules/data/sql/20-seed.sql          (INSERT ... ON CONFLICT, chạy lại an toàn)
    modules/data/documents/policies.json  (>= 40 tài liệu chính sách)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from policies import POLICIES  # noqa: E402

MODULE = HERE.parent
SQL_OUT = MODULE / "sql" / "20-seed.sql"
DOCS_OUT = MODULE / "documents" / "policies.json"

N_ACCOUNTS = 200
N_ORDERS = 2000
N_REQUESTS = 300
MILLION = 1_000_000
BASE_TIME = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)

REGIONS = ["Hà Nội", "TP. Hồ Chí Minh", "Đà Nẵng", "Hải Phòng",
           "Cần Thơ", "Bình Dương", "Đồng Nai", "Quảng Ninh"]
# Trần theo phân khúc (DOC-CREDIT-02). Contract của pipeline dùng cùng số.
SEGMENT_CAP = {"sme": 400 * MILLION, "mid": 2_000 * MILLION, "enterprise": 10_000 * MILLION}
SEGMENT_ORDER_MAX = {"sme": 200 * MILLION, "mid": 800 * MILLION, "enterprise": 3_000 * MILLION}

LEGAL_FORMS = ["Công ty TNHH", "Công ty Cổ phần"]
INDUSTRIES = ["Thương mại", "Xây dựng", "Thực phẩm", "Vận tải", "Dệt may", "Cơ khí",
              "Nông sản", "Điện tử", "Dược phẩm", "Nội thất", "Bao bì", "Logistics",
              "Thủy sản", "Vật liệu", "Công nghệ", "Du lịch"]
BRANDS = ["An Phát", "Minh Long", "Hưng Thịnh", "Phú Gia", "Thành Đạt", "Bảo Châu",
          "Đại Dương", "Hoàng Kim", "Sao Mai", "Tân Tiến", "Việt Hưng", "Nam Phong",
          "Trường Sơn", "Kim Ngân", "Hải Âu", "Thiên Phúc", "Gia Khang", "Đông Á",
          "Lạc Hồng", "Phương Nam", "Cửu Long", "Hồng Hà", "Ánh Dương", "Bình Minh"]
REASONS = ["Mở rộng kênh phân phối", "Tăng đơn hàng mùa cao điểm", "Ký hợp đồng khung mới",
           "Nhập nguyên liệu dự trữ", "Mở chi nhánh mới", "Bù vốn lưu động",
           "Đáp ứng đơn hàng xuất khẩu", "Thay đổi chu kỳ thanh toán"]


def q(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def ts(dt: datetime) -> str:
    return q(dt.strftime("%Y-%m-%d %H:%M:%S+00"))


def generate(seed: int) -> tuple[str, str]:
    rng = random.Random(seed)

    accounts = []
    used_names: set[str] = set()
    for i in range(N_ACCOUNTS):
        acc_id = f"C-{1001 + i}"
        segment = rng.choices(["sme", "mid", "enterprise"], weights=[55, 30, 15])[0]
        status = rng.choices(["active", "paused", "pending"], weights=[80, 10, 10])[0]
        name = f"{rng.choice(LEGAL_FORMS)} {rng.choice(INDUSTRIES)} {rng.choice(BRANDS)}"
        while name in used_names:
            name = f"{name} {rng.randint(2, 9)}"
        used_names.add(name)
        cap_m = SEGMENT_CAP[segment] // MILLION
        credit = rng.randint(cap_m // 10, cap_m) * MILLION
        if status == "pending":
            credit = min(credit, 50 * MILLION)
        updated = BASE_TIME - timedelta(minutes=rng.randint(0, 60 * 24 * 90))
        accounts.append((acc_id, name, rng.choice(REGIONS), segment, status, credit, updated))

    orders = []
    for i in range(N_ORDERS):
        acc = rng.choice(accounts)
        max_m = SEGMENT_ORDER_MAX[acc[3]] // MILLION
        amount = rng.randint(1, max_m) * MILLION
        status = rng.choices(["draft", "confirmed", "paid"], weights=[15, 35, 50])[0]
        updated = BASE_TIME - timedelta(minutes=rng.randint(0, 60 * 24 * 120))
        orders.append((f"O-{100001 + i}", acc[0], amount, status, updated))

    requests = []
    for i in range(N_REQUESTS):
        acc = rng.choice(accounts)
        cap_m = SEGMENT_CAP[acc[3]] // MILLION
        requested = rng.randint(max(1, cap_m // 20), max(1, cap_m // 3)) * MILLION
        status = rng.choices(["submitted", "approved", "rejected"], weights=[30, 45, 25])[0]
        updated = BASE_TIME - timedelta(minutes=rng.randint(0, 60 * 24 * 60))
        requests.append((f"R-{500001 + i}", acc[0], requested, rng.choice(REASONS), status,
                         f"seed-{seed}-{i:05d}", updated))

    lines = [
        f"-- Sinh bởi modules/data/seed/generate.py --seed {seed}. KHÔNG sửa tay.",
        "\\connect capstone",
        "BEGIN;",
    ]
    for chunk_start in range(0, len(accounts), 100):
        rows = ",\n  ".join(
            f"({q(a[0])}, {q(a[1])}, {q(a[2])}, {q(a[3])}, {q(a[4])}, {a[5]}, {ts(a[6])})"
            for a in accounts[chunk_start:chunk_start + 100])
        lines.append(
            "INSERT INTO crm.accounts (id, display_name, region, segment, status, credit_vnd, updated_at) VALUES\n  "
            + rows + "\nON CONFLICT (id) DO UPDATE SET display_name = EXCLUDED.display_name, "
            "region = EXCLUDED.region, segment = EXCLUDED.segment, status = EXCLUDED.status, "
            "credit_vnd = EXCLUDED.credit_vnd, updated_at = EXCLUDED.updated_at;")
    for chunk_start in range(0, len(orders), 250):
        rows = ",\n  ".join(
            f"({q(o[0])}, {q(o[1])}, {o[2]}, {q(o[3])}, {ts(o[4])})"
            for o in orders[chunk_start:chunk_start + 250])
        lines.append(
            "INSERT INTO erp.orders (id, account_id, amount_vnd, status, updated_at) VALUES\n  "
            + rows + "\nON CONFLICT (id) DO UPDATE SET account_id = EXCLUDED.account_id, "
            "amount_vnd = EXCLUDED.amount_vnd, status = EXCLUDED.status, updated_at = EXCLUDED.updated_at;")
    for chunk_start in range(0, len(requests), 150):
        rows = ",\n  ".join(
            f"({q(r[0])}, {q(r[1])}, {r[2]}, {q(r[3])}, {q(r[4])}, {q(r[5])}, {ts(r[6])})"
            for r in requests[chunk_start:chunk_start + 150])
        lines.append(
            "INSERT INTO erp.credit_requests (id, account_id, requested_vnd, reason, status, idempotency_key, updated_at) VALUES\n  "
            + rows + "\nON CONFLICT (id) DO NOTHING;")
    lines.append("COMMIT;")
    sql = "\n".join(lines) + "\n"

    docs = [
        {"id": d[0], "title": d[1], "category": d[2], "min_role": d[3], "content": d[4]}
        for d in POLICIES
    ]
    docs_json = json.dumps(docs, ensure_ascii=False, indent=2) + "\n"
    return sql, docs_json


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=28)
    parser.add_argument("--check", action="store_true", help="so với file đã có, không ghi")
    args = parser.parse_args()

    sql, docs = generate(args.seed)
    if args.check:
        ok = SQL_OUT.read_text(encoding="utf-8") == sql and DOCS_OUT.read_text(encoding="utf-8") == docs
        print("seed khớp file hiện có" if ok else "seed KHÁC file hiện có")
        return 0 if ok else 1
    SQL_OUT.write_bytes(sql.encode("utf-8"))
    DOCS_OUT.write_bytes(docs.encode("utf-8"))
    print(f"seed={args.seed}")
    print(f"sha256 {SQL_OUT.name}  {sha256(sql)}")
    print(f"sha256 {DOCS_OUT.name}  {sha256(docs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
