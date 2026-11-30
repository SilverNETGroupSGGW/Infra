"""Text scans of the release and web-hosting workflows; CI has only the stdlib."""

import re
import unittest

from tests.support import ROOT

WORKFLOW = (ROOT / ".github" / "workflows" / "flutter-release.yml").read_text()
HOSTING = (ROOT / ".github" / "workflows" / "flutter-web-hosting.yml").read_text()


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

    def test_web_hosting_input_replaces_pages(self):
        inputs = WORKFLOW.split("    inputs:\n", 1)[1].split("    secrets:\n", 1)[0]
        self.assertNotIn("      pages:\n", inputs)
        self.assertNotIn("type: boolean", inputs)
        self.assertIn("      web-hosting:\n", inputs)
        block = inputs.split("      web-hosting:\n", 1)[1]
        block = re.split(r"\n      [\w-]+:", block, maxsplit=1)[0]
        self.assertIn("        type: string\n", block + "\n")

    def test_web_hosting_job_calls_the_renamed_workflow(self):
        self.assertIn(
            "uses: $/.github/workflows/flutter-web-hosting.yml\n"
            "    with:\n"
            "      hosting: ${{ inputs.web-hosting }}\n",
            WORKFLOW,
        )
        self.assertFalse((ROOT / ".github/workflows/flutter-pages.yml").exists())

    def test_plan_checks_the_web_hosting_value(self):
        self.assertIn('fail "web-hosting is pages, firebase or empty', WORKFLOW)

    def test_firebase_job_is_pinned_and_scoped(self):
        self.assertRegex(
            HOSTING,
            r"# renovate: datasource=npm depName=firebase-tools\n"
            r"\s+FIREBASE_TOOLS_VERSION: \d+\.\d+\.\d+\n",
        )
        self.assertIn('"public": "site"', HOSTING)
        self.assertIn('npx --yes "firebase-tools@$FIREBASE_TOOLS_VERSION"', HOSTING)
        self.assertIn("providers/flutter-release", HOSTING)


if __name__ == "__main__":
    unittest.main()
