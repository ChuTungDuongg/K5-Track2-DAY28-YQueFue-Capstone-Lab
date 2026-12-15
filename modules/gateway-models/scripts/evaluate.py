"""Score frozen synthetic questions through Agent -> Gateway -> MCP -> Qdrant."""

import argparse
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[3]
DATASETS = ROOT / "modules/gateway-models/evaluation"


def post(base, route, payload, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with urlopen(Request(base + route, json.dumps(payload).encode(), headers), timeout=35) as response:
            return json.load(response)
    except HTTPError as exc:
        raise SystemExit(f"Evaluation request {route} failed (HTTP {exc.code}).") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:28101")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--split", choices=("dev", "held-out", "all"), default="all")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    env = dict(line.split("=", 1) for line in args.env_file.read_text(encoding="utf-8-sig").splitlines()
               if "=" in line and not line.lstrip().startswith("#"))
    token = post(base, "/auth/login", {"username": "viewer", "password": env["VIEWER_PASSWORD"]})["access_token"]
    datasets = {name: json.loads((DATASETS / f"{name}.json").read_text(encoding="utf-8"))
                for name in ("dev", "held-out")}
    questions = [case["question"].strip().casefold() for cases in datasets.values() for case in cases]
    ids = [case["id"] for cases in datasets.values() for case in cases]
    if len(questions) != len(set(questions)) or len(ids) != len(set(ids)):
        raise SystemExit("Synthetic splits contain duplicate questions or case IDs.")

    failed = False
    for name, cases in datasets.items():
        if args.split not in ("all", name):
            continue
        ranks = []
        empty_pass = empty_total = leaks = 0
        for case in cases:
            response = post(base, "/tools/call", {
                "tool": "search_documents",
                "args": {"query": case["question"], "category": "legal", "top_k": 5},
            }, token)
            rows = response["result"]["results"]
            leaks += sum(row.get("min_role") != "viewer" for row in rows)
            if not case["expect"]:
                empty_total += 1
                empty_pass += not rows
                print(f"{case['id']} empty={'yes' if not rows else 'no'}")
                continue
            rank = next((index for index, row in enumerate(rows, 1) if row["doc_id"] in case["expect"]
                         and row.get("citation", {}).get("doc_id") == row["doc_id"]), None)
            ranks.append(rank)
            print(f"{case['id']} rank={rank or 'miss'}")
        hit_count = sum(rank is not None for rank in ranks)
        mrr = sum(1 / rank for rank in ranks if rank) / len(ranks)
        print(f"{name}: Recall@5={hit_count}/{len(ranks)}, MRR@5={mrr:.3f}, "
              f"empty={empty_pass}/{empty_total}, restricted hits={leaks}")
        failed |= hit_count / len(ranks) < 0.8 or empty_pass != empty_total or leaks > 0
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
