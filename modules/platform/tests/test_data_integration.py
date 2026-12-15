"""Điểm nối F/B/D trên project Docker riêng; không gọi nhà cung cấp LLM."""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def core(tmp_path_factory):
    work = tmp_path_factory.mktemp("data-integration")
    for name in ("compose.yaml", ".env.example", "Makefile"):
        shutil.copy(ROOT / name, work)
    shutil.copytree(ROOT / "modules/platform", work / "modules/platform")
    for module in ("data", "gateway-models"):
        ref = "origin/main"
        subprocess.run(["tar", "xf", "-", "-C", str(work)], check=True,
                       input=subprocess.check_output(["git", "archive", ref, "modules/" + module], cwd=ROOT))
        print(module, subprocess.check_output(["git", "rev-parse", "--short", ref], cwd=ROOT, text=True).strip())
    env = os.environ.copy()
    for line in (work / ".env.example").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            env.pop(line.split("=", 1)[0], None)
    subprocess.run(["python3", "modules/platform/scripts/init-env.py"], cwd=work, env=env, check=True)
    project = "p4-data-" + uuid.uuid4().hex[:10]
    override = work / "ports.yaml"
    override.write_text('services:\n  minio:\n    ports: !override ["127.0.0.1::9000", "127.0.0.1::9001"]\n  qdrant:\n    ports: !override ["127.0.0.1::6333"]\n')
    base = ["docker", "compose", "-p", project, "-f", "compose.yaml", "-f", "modules/platform/compose.yaml"]
    dc = base + ["-f", "modules/data/compose.yaml", "-f", "modules/gateway-models/compose.yaml", "-f", str(override)]

    def command(*args, data=None, empty=False, check=True):
        return subprocess.run((base if empty else dc) + list(args), cwd=work, env=env,
                              input=data.encode("utf-8") if data is not None else None,
                              stdout=subprocess.PIPE, check=check).stdout.decode("utf-8")

    def sql(query, db="capstone"):
        return command("exec", "-T", "postgres", "psql", "-XqAt", "-U", "postgres", "-d", db,
                       "-v", "ON_ERROR_STOP=1", "-c", query).strip()

    def migrate(seed=False):
        return subprocess.run(["bash", "modules/platform/scripts/bootstrap-data.sh", "modules/data/sql",
                               "seed" if seed else "migrate"], cwd=work,
                              env={**env, "COMPOSE_PROJECT_NAME": project}, capture_output=True, text=True)

    try:
        command("up", "-d", "--build", "--wait", "--wait-timeout", "120", "postgres", "minio", "qdrant")
        for _ in range(2):
            command("exec", "-T", "minio", "sh", "-e", data=(work / "modules/platform/scripts/init-buckets.sh").read_text())
        yield work, env, command, sql, migrate
    finally:
        try:
            command("down", "--volumes")
            for service in ("minio", "pipeline"):
                image = project + "-" + service
                if subprocess.run(["docker", "image", "inspect", image], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                    subprocess.run(["docker", "image", "rm", image], check=True, stdout=subprocess.DEVNULL)
        finally:
            for name in (".env", ".llm.env"):
                (work / name).unlink(missing_ok=True)


def test_new_volume_sql_order_and_safe_migration(core):
    _, _, _, sql, migrate = core
    counts = sql("SELECT (SELECT count(*) FROM crm.accounts), (SELECT count(*) FROM erp.orders), (SELECT count(*) FROM erp.credit_requests)")
    assert all(int(n) > 0 for n in counts.split("|"))
    assert sql("SELECT rolreplication AND NOT rolsuper FROM pg_roles WHERE rolname='cdc'") == "t"
    assert sql("SELECT count(*) FROM pg_publication_tables WHERE pubname='day28_publication'") == "3"
    assert sql("SELECT has_table_privilege('agent_app','erp.credit_requests','INSERT') AND NOT has_table_privilege('agent_app','erp.credit_requests','UPDATE') AND NOT has_table_privilege('agent_app','erp.credit_requests','DELETE')") == "t"
    sql("CREATE TABLE public.platform_test_marker (value text); INSERT INTO public.platform_test_marker VALUES ('preserve')", "airflow")
    sql("UPDATE crm.accounts SET credit_vnd=credit_vnd+7 WHERE id='C-1001'")
    def checksum():
        return [sql(f"SELECT md5(string_agg(row_to_json(t)::text,',' ORDER BY id)) FROM {table} t")
                for table in ("crm.accounts", "erp.orders", "erp.credit_requests")]
    before = checksum()
    for _ in range(2):
        result = migrate()
        assert result.returncode == 0, result.stderr
    assert migrate(seed=True).returncode != 0
    assert checksum() == before
    assert sql("SELECT value FROM public.platform_test_marker", "airflow") == "preserve"
    print("PASS initial Data SQL follows role creation; source rows", counts, "; repeated migration preserves modified data and rejects reseed")


def test_airflow_and_pipeline_configuration(core):
    work, _, command, _, _ = core
    services = json.loads(command("config", "--format", "json"))["services"]
    if services["airflow"]["environment"]["AIRFLOW__WEBSERVER__SECRET_KEY"] != services["scheduler"]["environment"]["AIRFLOW__WEBSERVER__SECRET_KEY"]:
        pytest.fail("Airflow and scheduler must share the same secret", pytrace=False)
    assert len(services["airflow"]["environment"]["_AIRFLOW_WWW_USER_PASSWORD"]) >= 24
    assert services["pipeline"]["environment"]["S3_ACCESS_KEY"] == "day28-pipeline"
    assert services["pipeline"]["environment"]["S3_ACCESS_KEY"] != services["minio"]["environment"]["MINIO_ROOT_USER"]
    subprocess.run(["make", "-n", "models"], cwd=work, check=True, stdout=subprocess.DEVNULL)


def test_real_data_storage_uses_lake_only(core):
    _, _, command, _, _ = core
    print(command("build", "pipeline"))
    code = """
import pyarrow as pa
import pyarrow.fs as fs
from pipeline.config import Settings
from pipeline.storage import Lake
s = Settings.from_env()
lake = Lake(s.lake_uri, settings=s)
lake.write_json('platform-test/marker.json', {'value':42})
assert lake.read_json('platform-test/marker.json') == {'value':42}
lake.overwrite('platform-test/delta', pa.table({'id':[1], 'value':[42]}))
assert lake.read('platform-test/delta').to_pylist() == [{'id':1,'value':42}]
try:
    lake.fs.get_file_info(fs.FileSelector('artifacts', recursive=False))
except OSError:
    pass
else:
    raise AssertionError('pipeline user accessed artifacts')
print('PASS B JSON and Delta round trip on real MinIO; pipeline user denied artifacts')
"""
    print(command("run", "--rm", "--no-deps", "-T", "--entrypoint", "python", "pipeline", "-c", code))


def test_gateway_provisions_actual_pipeline_key_without_provider(core):
    work, env, command, _, _ = core
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", 28108))
        except OSError:
            pytest.skip("28108 is in use; preserve existing gateway")
    (work / ".llm.env").write_text("LLM_MODEL=gpt-4o-mini\nLLM_API_KEY=unused-no-provider-test\n")
    print(command("up", "-d", "--no-deps", "--wait", "--wait-timeout", "180", "litellm"))
    assert command("port", "litellm", "4000").strip() == "127.0.0.1:28108"
    for _ in range(2):
        result = subprocess.run(["python3", "modules/gateway-models/scripts/provision.py", "--metrics"], cwd=work, env=env, capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
    subprocess.run(["python3", "modules/platform/scripts/init-env.py"], cwd=work, env=env, check=True)
    services = json.loads(command("config", "--format", "json"))["services"]
    actual = services["pipeline"]["environment"]["LITELLM_API_KEY"]
    values = dict(line.split("=",1) for line in (work / ".env").read_text().splitlines() if "=" in line and not line.startswith("#"))
    if actual != values["LITELLM_PIPELINE_KEY"] or actual == values["LITELLM_MASTER_KEY"]:
        pytest.fail("Pipeline key does not match the gateway-issued key", pytrace=False)
    print("PASS D provisioner creates and reuses registered keys; B receives the same pipeline key; no provider/model call")
