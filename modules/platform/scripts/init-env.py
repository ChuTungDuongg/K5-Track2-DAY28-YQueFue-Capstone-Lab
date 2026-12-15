"""Bổ sung secret nội bộ và kiểm tra giá trị Compose đọc được trước khi ghi."""

import argparse
import json
import os
import re
import secrets
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile


def generate(name):
    prefix = {"LITELLM_MASTER_KEY": "sk-", "LANGFUSE_PUBLIC_KEY": "pk-lf-",
              "LANGFUSE_SECRET_KEY": "sk-lf-"}.get(name, "")
    return f"{name}={prefix}{secrets.token_hex(32 if name == 'LANGFUSE_ENCRYPTION_KEY' else 16)}"


def validate(path, names):
    # Dùng chính Compose để xử lý dấu nháy, chú thích và nội suy trong .env.
    service = {"image": "scratch", "env_file": [str(path)]}
    result = subprocess.run(
        ["docker", "compose", "--env-file", str(path), "-f", "-", "config", "--format", "json"],
        input=json.dumps({"services": {"check": service}}),
        capture_output=True, text=True,
    )
    if result.returncode:
        raise SystemExit("Không đọc được .env. Kiểm tra Docker Compose và cú pháp file.")
    values = json.loads(result.stdout)["services"]["check"]["environment"]
    for name in names:
        value = values.get(name) or ""
        if len(value.strip()) < 24 or len(os.getenv(name, value).strip()) < 24:
            raise SystemExit(f"{name} cần ít nhất 24 ký tự. Kiểm tra .env và biến shell.")
        if name == "LANGFUSE_ENCRYPTION_KEY" and not re.fullmatch(r"[0-9a-fA-F]{64}", os.getenv(name, value)):
            raise SystemExit("LANGFUSE_ENCRYPTION_KEY cần đúng 64 ký tự hex.")


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--env-file", type=Path, default=Path(".env"))
args = parser.parse_args()
os.umask(0o077)
defaults = dict(re.findall(r"^([A-Z][A-Z0-9_]*)=(.*)$", Path(".env.example").read_text(encoding="utf-8"), re.M))
names = [name for name, value in defaults.items() if not value]
env = args.env_file
provider = Path(".llm.env")
if not provider.exists():
    provider.touch()
provider.chmod(0o600)

original = ""
if env.exists():
    env.chmod(0o600)
    original = env.read_text(encoding="utf-8")
lines = original.splitlines(keepends=True)

seen = set()
for i, line in enumerate(lines):
    match = re.match(r"^\s*(?:export\s+)?(\w+)\s*=(.*)", line)
    if not match or match[1] not in defaults:
        continue
    name, value = match.groups()
    if name in seen:
        raise SystemExit(f".env có nhiều dòng khai báo {name}. Chỉ giữ một dòng.")
    seen.add(name)
    blank = re.fullmatch(r"""[ \t]*(?:''|"")?([ \t]+#.*)?[ \t]*""", value)
    if blank:
        assignment = generate(name) if name in names else f"{name}={defaults[name]}"
        lines[i] = assignment + (blank[1] or "") + "\n"

missing = [name for name in defaults if name not in seen]
if missing and lines and not lines[-1].endswith("\n"):
    lines.append("\n")
lines.extend((generate(name) if name in names else f"{name}={defaults[name]}") + "\n" for name in missing)

if "".join(lines) == original:
    validate(env.resolve(), names)
else:
    with NamedTemporaryFile("w", encoding="utf-8", dir=env.parent, prefix=".env.", suffix=".tmp", delete=False) as tmp:
        tmp.writelines(lines)
    try:
        validate(tmp.name, names)
        os.replace(tmp.name, env)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
