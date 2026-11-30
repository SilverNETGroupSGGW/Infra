"""Runs a release build command with the variables of the BUILD_ENV secret:
NAME=value lines that the app's release.yml composes from its own secrets.
Each value is masked in the log before the command starts; only the command
gets the variables.

Usage:
  build_env.py COMMAND [ARG...]"""

import os
import re
import sys

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# A guard against mistakes, not a security boundary: the app's build code runs
# in the same step anyway. The workflow or the runner sets these.
RESERVED = {
    "BUILD_ENV", "HOME", "PATH", "KEY_ALIAS", "KEY_PASSWORD", "STORE_PASSWORD",
    "CHANNEL",
}
RESERVED_PREFIXES = ("ACTIONS_", "GITHUB_", "MISE_", "RUNNER_")


def parse(text):
    """Returns {name: value}; raises ValueError naming the line, never its
    content, since a value may have spilled onto it."""
    result = {}
    for number, line in enumerate(text.split("\n"), 1):
        line = line.removesuffix("\r")
        if not line.strip():
            continue
        name, sep, value = line.partition("=")
        if not sep or not NAME.fullmatch(name):
            raise ValueError(
                f"BUILD_ENV line {number} is not NAME=value (a name such as "
                "TURN_SERVER, no spaces around =, one line per value)"
            )
        if name in RESERVED or name.startswith(RESERVED_PREFIXES):
            raise ValueError(f"BUILD_ENV line {number} uses a name the workflow or the runner sets")
        if name in result:
            raise ValueError(f"BUILD_ENV line {number} repeats a name from an earlier line")
        result[name] = value
    return result


def mask(value):
    """The add-mask workflow command for value, escaped as @actions/core does."""
    escaped = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::add-mask::{escaped}"


def main(argv):
    if not argv:
        sys.exit(__doc__)
    env = dict(os.environ)
    try:
        variables = parse(env.pop("BUILD_ENV", ""))
    except ValueError as error:
        sys.exit(f"::error::{error}")
    for value in variables.values():
        if value:
            print(mask(value))
    # Before exec replaces the process, or the masks stay in the buffer.
    sys.stdout.flush()
    env.update(variables)
    os.execvpe(argv[0], argv, env)


if __name__ == "__main__":
    main(sys.argv[1:])
