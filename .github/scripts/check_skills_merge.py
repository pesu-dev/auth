#!/usr/bin/env python3
"""Decide whether the agent skills update's pull request may merge without a person.

Used by .github/workflows/update_skills.yml, which merges it as a GitHub App that dev's rules let through. That skips
the approval, the merge queue and the required checks alike, so what still has to hold is checked here first: the pull
request is the app's own, nobody has held it, it is only the commit the workflow compared with the change it expects,
and that commit passed every check dev requires. The approval was given in pesu-dev/skills, where the change was made.

Reads what the GitHub API answered from files the workflow saved, prints the decision, and writes ``merge=true`` or
``merge=false`` to ``$GITHUB_OUTPUT``. Anything missing or unexpected means no merge.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

BOT = "pesu-dev-gh-app[bot]"
BASE = "dev"


def required_checks(rules: list[dict[str, Any]]) -> dict[str, int | None]:
    """List the checks a branch's rules require.

    Args:
        rules (list[dict[str, Any]]): The rules that apply to the branch.

    Returns:
        dict[str, int | None]: Each required check's name, with the id of the app that has to report it, or None if
        any app may.
    """
    return {
        check["context"]: check.get("integration_id")
        for rule in rules
        if rule["type"] == "required_status_checks"
        for check in rule["parameters"]["required_status_checks"]
    }


def check_result(check_runs: list[dict[str, Any]], name: str, app_id: int | None) -> str:
    """Find how a check ended on a commit, going by its latest run.

    Args:
        check_runs (list[dict[str, Any]]): The commit's check runs.
        name (str): The check's name.
        app_id (int | None): The app that has to report it, or None if any app may.

    Returns:
        str: Its conclusion, such as ``success``, or ``not finished`` or ``missing``.
    """
    runs = [run for run in check_runs if run["name"] == name and app_id in (None, run["app"]["id"])]
    if not runs:
        return "missing"
    return max(runs, key=lambda run: run["id"])["conclusion"] or "not finished"


def reasons_to_wait(
    pull: dict[str, Any],
    rules: list[dict[str, Any]],
    check_runs: list[dict[str, Any]],
    head: str,
) -> list[str]:
    """List what stops the pull request from merging by itself.

    Args:
        pull (dict[str, Any]): The pull request.
        rules (list[dict[str, Any]]): The rules that apply to dev.
        check_runs (list[dict[str, Any]]): The check runs on ``head``.
        head (str): The commit the workflow compared with the change it expects.

    Returns:
        list[str]: Every reason, empty if it may merge.
    """
    reasons = []
    if pull["user"]["login"] != BOT:
        reasons.append(f"{pull['user']['login']} opened it, not {BOT}")
    if pull["state"] != "open":
        reasons.append(f"it is {pull['state']}")
    if pull["draft"]:
        reasons.append("it is a draft")
    if pull["base"]["ref"] != BASE:
        reasons.append(f"it targets {pull['base']['ref']}, not {BASE}")
    if pull["head"]["sha"] != head:
        reasons.append(f"it has moved on from {head}")
    # The workflow compared only the last commit, so another one beneath it would go unseen
    if pull["commits"] != 1:
        reasons.append(f"it has {pull['commits']} commits, not 1")

    required = required_checks(rules)
    if not required:
        reasons.append(f"no required checks were found for {BASE}")
    for name, app_id in required.items():
        if (result := check_result(check_runs, name, app_id)) != "success":
            reasons.append(f"the check {name!r} is {result}")
    return reasons


def main() -> int:
    """Read the saved answers, and report the decision.

    Returns:
        int: 0 whenever a decision was reached, whichever it is.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pull", type=Path, required=True, help="The pull request, as the API returns it.")
    parser.add_argument("--rules", type=Path, required=True, help="The rules that apply to dev.")
    parser.add_argument("--check-runs", type=Path, required=True, help="The check runs on --head.")
    parser.add_argument("--head", required=True, help="The commit compared with the expected change.")
    args = parser.parse_args()

    pull = json.loads(args.pull.read_text())
    rules = json.loads(args.rules.read_text())
    check_runs = json.loads(args.check_runs.read_text())["check_runs"]
    reasons = reasons_to_wait(pull, rules, check_runs, args.head)

    if reasons:
        print(f"::notice::Pull request #{pull['number']} is not merged: {'; '.join(reasons)}.")
    else:
        print(f"Pull request #{pull['number']} may merge: every check {BASE} requires passed on {args.head}.")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        output.write(f"merge={'false' if reasons else 'true'}\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())  # pragma: no cover
