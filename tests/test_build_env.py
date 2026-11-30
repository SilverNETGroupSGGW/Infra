"""Tests scripts/build_env.py, which runs a release build command with the
variables of the BUILD_ENV secret."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import ROOT

SCRIPT = ROOT / "scripts" / "build_env.py"
spec = importlib.util.spec_from_file_location("build_env", SCRIPT)
build_env = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_env)

SECRET = "s3cret-value"
# Prints the variables the build would see and whether BUILD_ENV leaked through.
CHILD = (
    "import json, os; print(json.dumps({k: os.environ.get(k) for k in "
    "('TURN_SERVER', 'TURN_PASSWORD', 'EMPTY')} | {'BUILD_ENV': 'BUILD_ENV' in os.environ}))"
)


def run(*args, build_env_value=None):
    env = {k: v for k, v in os.environ.items() if k != "BUILD_ENV"}
    if build_env_value is not None:
        env["BUILD_ENV"] = build_env_value
    return subprocess.run([sys.executable, str(SCRIPT), *args], env=env,
                          capture_output=True, text=True, timeout=30)


class Parse(unittest.TestCase):
    def test_value_is_everything_after_the_first_equals(self):
        self.assertEqual(build_env.parse("A=b=c:?"), {"A": "b=c:?"})

    def test_blank_lines_are_skipped(self):
        self.assertEqual(build_env.parse("\nA=1\n   \n\t\nB=2\n"), {"A": "1", "B": "2"})

    def test_crlf(self):
        self.assertEqual(build_env.parse("X=1\r\nY=2\r\n"), {"X": "1", "Y": "2"})

    def test_empty_value(self):
        self.assertEqual(build_env.parse("E="), {"E": ""})

    def test_quotes_are_kept(self):
        self.assertEqual(build_env.parse('Q="x"'), {"Q": '"x"'})

    def test_empty_text(self):
        self.assertEqual(build_env.parse(""), {})

    def assert_refused(self, text, line, name=None):
        with self.assertRaises(ValueError) as caught:
            build_env.parse(text)
        message = str(caught.exception)
        self.assertIn(f"line {line}", message)
        self.assertNotIn(SECRET, message)
        # A name may be part of a value spilled onto its own line.
        if name:
            self.assertNotIn(name, message)

    def test_malformed_lines(self):
        for text in (SECRET, f"bad key={SECRET}", f"1A={SECRET}", f"={SECRET}",
                     f"A ={SECRET}"):
            with self.subTest(text=text):
                self.assert_refused(f"OK=1\n{text}", 2)

    def test_duplicate_name(self):
        self.assert_refused(f"SPILLED=1\n\nSPILLED={SECRET}", 3, "SPILLED")

    def test_reserved_names(self):
        for name in ("BUILD_ENV", "HOME", "PATH", "KEY_ALIAS", "KEY_PASSWORD",
                     "STORE_PASSWORD", "CHANNEL"):
            with self.subTest(name=name):
                self.assert_refused(f"{name}={SECRET}", 1)

    def test_reserved_prefixes(self):
        for name in ("ACTIONS_RUNTIME_TOKEN", "GITHUB_TOKEN", "MISE_ENV", "RUNNER_TEMP"):
            with self.subTest(name=name):
                self.assert_refused(f"{name}={SECRET}", 1, name)


class Mask(unittest.TestCase):
    def test_percent(self):
        self.assertEqual(build_env.mask("50%off"), "::add-mask::50%25off")

    def test_line_breaks(self):
        self.assertEqual(build_env.mask("a\rb\nc"), "::add-mask::a%0Db%0Ac")


class Cli(unittest.TestCase):
    def test_masks_then_runs_with_the_variables(self):
        result = run(sys.executable, "-c", CHILD, build_env_value=(
            "TURN_SERVER=turn:h:3478?transport=udp\nTURN_PASSWORD=p%w\nEMPTY="))
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[:2], ["::add-mask::turn:h:3478?transport=udp",
                                     "::add-mask::p%25w"])
        self.assertEqual(len(lines), 3)
        self.assertEqual(json.loads(lines[2]), {
            "TURN_SERVER": "turn:h:3478?transport=udp",
            "TURN_PASSWORD": "p%w",
            "EMPTY": "",
            "BUILD_ENV": False,
        })

    def test_without_build_env_runs_the_command_unchanged(self):
        result = run(sys.executable, "-c", "print('built')")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "built\n")

    def test_exit_code_passes_through(self):
        result = run(sys.executable, "-c", "raise SystemExit(3)", build_env_value="A=1")
        self.assertEqual(result.returncode, 3)

    def test_malformed_build_env_fails_before_the_command(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "ran"
            result = run(sys.executable, "-c",
                         f"open({str(marker)!r}, 'w').close()",
                         build_env_value=f"A=1\n{SECRET}")
            self.assertEqual(result.returncode, 1)
            self.assertTrue(result.stderr.startswith("::error::"), result.stderr)
            self.assertNotIn(SECRET, result.stderr + result.stdout)
            self.assertFalse(marker.exists())

    def test_no_command(self):
        result = run()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Usage:", result.stderr)


if __name__ == "__main__":
    unittest.main()
