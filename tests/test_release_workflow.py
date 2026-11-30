"""Checks that flutter-release.yml hands the BUILD_ENV secret to every build
task through scripts/build_env.py; a text scan, since CI has only the stdlib."""

import unittest

from tests.support import ROOT

WORKFLOW = (ROOT / ".github" / "workflows" / "flutter-release.yml").read_text()


class ReleaseWorkflowTest(unittest.TestCase):
    def test_every_build_task_runs_through_the_helper(self):
        lines = [line for line in WORKFLOW.splitlines() if "mise run build:" in line]
        self.assertEqual(len(lines), 3)
        for line in lines:
            self.assertIn("python3 .infra/scripts/build_env.py mise run build:", line)

    def test_secret_is_declared(self):
        secrets = WORKFLOW.split("    secrets:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertIn("      BUILD_ENV:\n", secrets)

    def test_secret_reaches_both_build_steps(self):
        self.assertEqual(WORKFLOW.count("BUILD_ENV: ${{ secrets.BUILD_ENV }}"), 2)

    def test_both_build_jobs_check_out_the_helper(self):
        self.assertEqual(WORKFLOW.count("sparse-checkout: scripts/build_env.py"), 2)
        self.assertEqual(WORKFLOW.count("sparse-checkout-cone-mode: false"), 2)

    def test_plan_warns_that_ios_gets_no_build_env(self):
        self.assertIn("BUILD_ENV_SET: ${{ secrets.BUILD_ENV != '' }}", WORKFLOW)
        self.assertIn("::warning::The iOS archive does not get BUILD_ENV", WORKFLOW)


if __name__ == "__main__":
    unittest.main()
