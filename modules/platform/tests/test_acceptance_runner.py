"""Kiểm tra bộ chạy và log, không thực thi các ca acceptance nghiệp vụ."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "modules/platform/scripts/run-acceptance.sh"


class AcceptanceRunnerTest(unittest.TestCase):
    def test_models_target_uses_delivered_default(self):
        with TemporaryDirectory() as directory:
            work = Path(directory)
            shutil.copy(ROOT / "Makefile", work)
            script = work / "modules/gateway-models/scripts/models.py"
            script.parent.mkdir(parents=True)
            script.write_text("from pathlib import Path\nPath('models-called').touch()\n")
            env = os.environ.copy()
            env.pop("MODELS_COMMAND", None)
            env.pop("BOOTSTRAP_COMMAND", None)
            result = subprocess.run(["make", "models"], cwd=work, env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((work / "models-called").exists())

    def run_suite(self, directory, suite, command=None):
        env = os.environ.copy()
        env.pop("ACCEPTANCE_COMMAND", None)
        env.pop("LEGAL_COMMAND", None)
        env["GIT_DIR"] = subprocess.check_output(
            ["git", "rev-parse", "--absolute-git-dir"], cwd=ROOT, text=True
        ).strip()
        if command is not None:
            env["LEGAL_COMMAND" if suite == "legal" else "ACCEPTANCE_COMMAND"] = command
        return subprocess.run(["bash", str(SCRIPT), suite], cwd=directory,
                              env=env, capture_output=True, text=True)

    def test_lab_and_legal_have_separate_logs(self):
        with TemporaryDirectory() as directory:
            for suite in ("lab", "legal"):
                result = self.run_suite(directory, suite, "printf 'assertion fixture\\n'")
                self.assertEqual(result.returncode, 0, result.stderr)
                files = list((Path(directory) / "evidence").glob(f"test-{suite}-*.txt"))
                self.assertEqual(len(files), 1)
                text = files[0].read_text()
                self.assertIn(f"{suite} acceptance", text)
                self.assertIn("Revision ", text)
                self.assertIn("Exit code: 0", text)

    def test_pipeline_failure_preserves_exit_code(self):
        with TemporaryDirectory() as directory:
            result = self.run_suite(directory, "lab", "exit 7 | cat")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Exit code: 7", result.stdout)

    def test_default_lab_command_and_unknown_suite(self):
        with TemporaryDirectory() as directory:
            fixture = Path(directory) / "tests" / "acceptance.py"
            fixture.parent.mkdir()
            fixture.write_text("print('default acceptance invoked')\n", encoding="utf-8")
            for suite in ("legal", "unknown"):
                result = self.run_suite(directory, suite)
                self.assertNotEqual(result.returncode, 0)
            self.assertFalse((Path(directory) / "evidence").exists())
            result = self.run_suite(directory, "lab")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("default acceptance invoked", result.stdout)
