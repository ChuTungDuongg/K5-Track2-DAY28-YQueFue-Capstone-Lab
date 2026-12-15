"""Exercise a real CRM-to-Gold-to-ERP flow on an isolated acceptance project."""

import argparse
import re
import time

from acceptance import Failure, Suite, contains, request, require, require_numbers, utc


def demo(project):
    suite = Suite(argparse.Namespace(project=project, agent_url=None, research_url=None,
                                     pipeline_url=None, cases=None))
    token = suite.container_env(suite.container("pipeline"), "PIPELINE_TOKEN", secret=True)
    account = suite.create_fixture()

    def facts(credit, after=-1):
        deadline = time.monotonic() + 145
        while time.monotonic() < deadline:
            try:
                row = request(suite.pipeline, f"/facts/{account}", bearer=token, timeout=5)
                if row["credit_vnd"] == credit and row["gold_version"] > after:
                    return row["gold_version"]
            except Failure:
                pass
            time.sleep(3)
        raise Failure("scheduler did not publish the expected CRM facts")

    def erp_rows():
        return suite.sql(f"SELECT id, requested_vnd, reason, status FROM erp.credit_requests WHERE account_id = '{account}'")

    try:
        credit = int(suite.psql(f"SELECT credit_vnd FROM crm.accounts WHERE id = '{account}'"))
        before = facts(credit)
        print(f"{utc()} fixture={account} credit={credit} gold_before={before}", flush=True)
        started = time.monotonic()
        credit = int(suite.psql(f"UPDATE crm.accounts SET credit_vnd=credit_vnd+1000000, updated_at=now() "
                                f"WHERE id = '{account}' RETURNING credit_vnd"))
        after = facts(credit, before)
        events = request(suite.pipeline, "/lineage/events?limit=30", bearer=token)["events"]
        require(any(event.get("eventType") == "COMPLETE" for event in events), "missing Pipeline lineage")
        print(f"{utc()} credit={credit} gold_after={after} cdc_to_gold_seconds={time.monotonic()-started:.3f}", flush=True)
        answer = suite.chat(f"Tra Gold cho khách {account}. Nêu hạn mức VND và gold_version, "
                            "đồng thời kiểm lineage.", tools=("query_gold", "get_lineage"))["answer"]
        require_numbers(answer, credit, after)

        amount = credit + 10_000_000
        reason = f"bổ sung hạn mức theo hợp đồng {suite.tag}"
        message = f"Tạo yêu cầu nâng hạn mức {amount} VND cho {account}, lý do nguyên văn “{reason}”."

        def submit(thread=None):
            pending = suite.chat(message, tools=("create_credit_request",), status="approval_required", thread=thread)
            detail = pending.get("interrupt", {})
            require((detail.get("account_id"), detail.get("requested_vnd"), detail.get("reason")) ==
                    (account, amount, reason), "proposal payload does not match the request")
            require(len(erp_rows()) == (1 if thread else 0), "unexpected ERP write before approval")
            decision = suite.resume("analyst", pending["thread_id"], True)
            return pending["thread_id"], decision["answer"]

        thread, answer = submit()
        rows = erp_rows()
        require(len(rows) == 1, "approval did not create exactly one ERP row")
        row = rows[0]
        require((row["requested_vnd"], row["reason"], row["status"]) == (amount, reason, "submitted"),
                "stored ERP row differs from the approved request")
        contains(answer, row["id"])
        _, replay = submit(thread)
        contains(replay, row["id"])
        require(erp_rows() == rows, "replay changed ERP rows")
        suite.verify_traces()
        print(f"{utc()} ERP request={row['id']} approved once; replay unchanged; trace checks PASS", flush=True)
    finally:
        suite.remove_fixture(account)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"day28-acceptance(?:-[a-z0-9]+)*", args.project):
        parser.error("use an isolated day28-acceptance project")
    try:
        demo(args.project)
    except Failure as exc:
        raise SystemExit(f"Demo failed: {exc}") from None
