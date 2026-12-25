#!/usr/bin/env python3
"""Decide what .github/workflows/ci_checks.yml should do about the version of a pull request.

The author should have raised it already; this is for when they forgot, or somebody else was faster.

A version the developer changed is theirs and is kept. One they did not change, or one that another pull
request has taken since, becomes dev's next minor version. When dev's version has moved since the branch
left it, dev has to be merged into the branch first: both sides would otherwise change the same line.

Prints the decision as step outputs: ``action=keep``, ``action=merge``, or ``action=bump`` and ``version=``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from check_version_bump import format_version, next_versions, parse_version, read_project_version


def plan(fork: str, head: str, dev: str) -> dict[str, str]:
    """Decide what to do about a pull request's version.

    Args:
        fork (str): The version where the branch left dev.
        head (str): The version on the branch.
        dev (str): The version on dev now.

    Returns:
        dict[str, str]: The step outputs: the action, and the new version when it is a bump.
    """
    if head not in (fork, dev):
        return {"action": "keep"}
    if fork != dev:
        return {"action": "merge"}
    return {"action": "bump", "version": format_version(next_versions(parse_version(dev))["minor"])}


def main() -> int:
    """Read the three versions and print the decision.

    Returns:
        int: Always 0.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fork-pyproject", type=Path, required=True, help="pyproject.toml where the branch left dev")
    parser.add_argument("--head-pyproject", type=Path, required=True)
    parser.add_argument("--dev-pyproject", type=Path, required=True)
    args = parser.parse_args()

    outputs = plan(*map(read_project_version, (args.fork_pyproject, args.head_pyproject, args.dev_pyproject)))
    for name, value in outputs.items():
        print(f"{name}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
