"""Tests for .github/scripts/check_skills_merge.py, which decides if a skills update merges without a person."""

import json

import pytest

HEAD = "4a9081d"
ACTIONS = 15368
GREENLIGHT = "Greenlight - CI checks"
ASSIGNED = "Assigned to issue"


def _pull(**changes):
    return {
        "number": 294,
        "state": "open",
        "draft": False,
        "commits": 1,
        "user": {"login": "pesu-dev-gh-app[bot]"},
        "base": {"ref": "dev"},
        "head": {"sha": HEAD},
    } | changes


def _rules(*names, app_id=ACTIONS):
    """What GitHub lists for dev: the required checks among rules of other types."""
    checks = [{"context": name, "integration_id": app_id} for name in names]
    return [
        {"type": "deletion"},
        {"type": "pull_request", "parameters": {"required_approving_review_count": 1}},
        {"type": "required_status_checks", "parameters": {"required_status_checks": checks}},
    ]


def _run(name, conclusion="success", run_id=1, app_id=ACTIONS):
    return {"id": run_id, "name": name, "conclusion": conclusion, "app": {"id": app_id}}


RULES = _rules(GREENLIGHT, ASSIGNED)
PASSED = [_run(GREENLIGHT), _run(ASSIGNED), _run("Version check")]


def test_the_apps_own_tested_commit_may_merge(skills_merge_check):
    assert skills_merge_check.reasons_to_wait(_pull(), RULES, PASSED, HEAD) == []


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"user": {"login": "contributor"}}, "contributor opened it, not pesu-dev-gh-app[bot]"),
        ({"user": {"login": "dependabot[bot]"}}, "dependabot[bot] opened it, not pesu-dev-gh-app[bot]"),
        ({"state": "closed"}, "it is closed"),
        ({"draft": True}, "it is a draft"),
        ({"base": {"ref": "main"}}, "it targets main, not dev"),
        ({"head": {"sha": "0000000"}}, f"it has moved on from {HEAD}"),
        ({"commits": 2}, "it has 2 commits, not 1"),
    ],
)
def test_anything_else_about_the_pull_request_waits(skills_merge_check, changes, reason):
    assert skills_merge_check.reasons_to_wait(_pull(**changes), RULES, PASSED, HEAD) == [reason]


@pytest.mark.parametrize(
    ("check_runs", "reason"),
    [
        ([_run(GREENLIGHT, "failure"), _run(ASSIGNED)], f"the check '{GREENLIGHT}' is failure"),
        ([_run(GREENLIGHT), _run(ASSIGNED, "cancelled")], f"the check '{ASSIGNED}' is cancelled"),
        # Skipped is no pass: nothing was checked
        ([_run(GREENLIGHT, "skipped"), _run(ASSIGNED)], f"the check '{GREENLIGHT}' is skipped"),
        ([_run(GREENLIGHT, None), _run(ASSIGNED)], f"the check '{GREENLIGHT}' is not finished"),
        ([_run(GREENLIGHT)], f"the check '{ASSIGNED}' is missing"),
        # Another app's check of the same name does not count
        ([_run(GREENLIGHT, app_id=1), _run(ASSIGNED)], f"the check '{GREENLIGHT}' is missing"),
    ],
)
def test_a_required_check_that_did_not_pass_waits(skills_merge_check, check_runs, reason):
    assert skills_merge_check.reasons_to_wait(_pull(), RULES, check_runs, HEAD) == [reason]


@pytest.mark.parametrize("newest_first", [True, False])
@pytest.mark.parametrize(
    ("older", "newer", "reasons"),
    [
        ("failure", "success", []),
        ("success", "failure", [f"the check '{GREENLIGHT}' is failure"]),
        ("success", None, [f"the check '{GREENLIGHT}' is not finished"]),
    ],
)
def test_only_the_latest_run_of_a_check_counts(skills_merge_check, older, newer, reasons, newest_first):
    runs = [_run(GREENLIGHT, older, run_id=1), _run(GREENLIGHT, newer, run_id=2)]
    check_runs = [_run(ASSIGNED), *(reversed(runs) if newest_first else runs)]

    assert skills_merge_check.reasons_to_wait(_pull(), RULES, check_runs, HEAD) == reasons


def test_a_check_that_is_not_required_may_fail(skills_merge_check):
    assert skills_merge_check.reasons_to_wait(_pull(), RULES, [*PASSED, _run("preview", "failure")], HEAD) == []


def test_a_check_any_app_may_report_counts_from_any(skills_merge_check):
    rules = _rules(GREENLIGHT, app_id=None)

    assert skills_merge_check.reasons_to_wait(_pull(), rules, [_run(GREENLIGHT, app_id=1)], HEAD) == []


@pytest.mark.parametrize("rules", [[], [{"type": "deletion"}], _rules()])
def test_no_required_checks_waits(skills_merge_check, rules):
    """Rules that could not be read must not look like rules that ask for nothing."""
    assert skills_merge_check.reasons_to_wait(_pull(), rules, PASSED, HEAD) == ["no required checks were found for dev"]


def test_every_reason_is_listed(skills_merge_check):
    assert skills_merge_check.reasons_to_wait(_pull(draft=True, commits=3), RULES, [_run(ASSIGNED)], HEAD) == [
        "it is a draft",
        "it has 3 commits, not 1",
        f"the check '{GREENLIGHT}' is missing",
    ]


@pytest.mark.parametrize(
    ("pull", "output", "message"),
    [
        (_pull(), "merge=true\n", f"Pull request #294 may merge: every check dev requires passed on {HEAD}."),
        (_pull(draft=True), "merge=false\n", "::notice::Pull request #294 is not merged: it is a draft."),
    ],
)
def test_reports_the_decision_to_the_workflow(skills_merge_check, tmp_path, monkeypatch, capsys, pull, output, message):
    arguments = ["check", "--head", HEAD]
    for name, content in (("pull", pull), ("rules", RULES), ("check-runs", {"check_runs": PASSED})):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(content))
        arguments += [f"--{name}", str(path)]
    monkeypatch.setattr("sys.argv", arguments)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    (tmp_path / "output").write_text("same=true\n")

    assert skills_merge_check.main() == 0
    assert (tmp_path / "output").read_text() == "same=true\n" + output
    assert capsys.readouterr().out == message + "\n"
