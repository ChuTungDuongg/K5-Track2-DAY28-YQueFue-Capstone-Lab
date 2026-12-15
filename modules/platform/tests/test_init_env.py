import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

PLATFORM = Path(__file__).resolve().parents[1]


class InitEnvTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        shutil.copy(PLATFORM.parents[1] / ".env.example", self.root)
        self.env = self.root / ".env"
        self.provider = self.root / ".llm.env"

    def init_env(self, **overrides):
        return subprocess.run(
            [sys.executable, PLATFORM / "scripts/init-env.py"],
            cwd=self.root, text=True, capture_output=True,
            env={**os.environ, **overrides},
        )

    def test_create_and_repeat(self):
        self.init_env().check_returncode()
        initial = self.env.read_text()
        values = dict(line.split("=", 1) for line in initial.splitlines())
        template = dict(line.split("=", 1) for line in (self.root / ".env.example").read_text(encoding="utf-8").splitlines()
                        if line and not line.startswith("#") and "=" in line)
        self.assertEqual(set(values), set(template))
        self.assertNotIn("LLM_API_KEY", values)
        self.assertNotIn("LLM_MODEL", values)
        self.assertTrue(all(len(values[name]) >= 24 for name, value in template.items() if not value))
        self.assertEqual(values["MINIO_ROOT_USER"], "minioadmin")
        self.assertEqual(values["PIPELINE_S3_ACCESS_KEY"], "day28-pipeline")
        self.assertNotIn("LITELLM_PIPELINE_KEY", values)
        self.assertEqual(len(set(values.values())), len(values))
        self.assertEqual(self.provider.read_text(), "")

        self.provider.write_text("LLM_MODEL=local-test\n")
        self.init_env().check_returncode()
        self.assertEqual(self.env.read_text(), initial)
        self.assertEqual(self.provider.read_text(), "LLM_MODEL=local-test\n")

    def test_repair(self):
        self.env.write_text("JWT_SECRET=existing#value-at-least-24\nPG_ADMIN_PASSWORD=  # admin\nEXTRA=1")
        self.provider.touch()
        for path in (self.env, self.provider):
            path.chmod(0o644)
        self.init_env().check_returncode()
        if os.name == "posix":
            for path in (self.env, self.provider):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        repaired = self.env.read_text()
        self.assertIn("JWT_SECRET=existing#value-at-least-24\n", repaired)
        self.assertIn("EXTRA=1\n", repaired)
        self.assertRegex(repaired, r"PG_ADMIN_PASSWORD=\S{24,} # admin")
        self.assertRegex(repaired, r"SANDBOX_TOKEN=\S{24,}")

    def test_reject_invalid_without_overwriting_or_logging(self):
        for value in ("short", "${DAY28_MISSING_VARIABLE:-}", '"short" # comment',
                      "private-value-at-least-24\nJWT_SECRET="):
            with self.subTest(value=value):
                content = f"JWT_SECRET={value}\n"
                self.env.write_text(content)
                result = self.init_env()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("JWT_SECRET", result.stderr)
                self.assertNotIn(value.splitlines()[0], result.stdout + result.stderr)
                self.assertEqual(self.env.read_text(), content)
                self.assertFalse(list(self.root.glob(".env.*.tmp")))

    def test_short_shell_override(self):
        result = self.init_env(JWT_SECRET="short")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("JWT_SECRET", result.stderr)
        self.assertFalse(self.env.exists())
