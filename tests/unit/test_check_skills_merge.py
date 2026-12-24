"""Tests for .github/scripts/check_skills_merge.py, which decides if a skills update merges without a person."""

import json

import pytest


def _pull(**changes):
    """The app's own pull request, as the API returns it."""
    return {
        "number": 294,
        "state": "open",
        "draft": False,
        "commits": 1,
        "user": {"login": "pesu-dev-gh-app[bot]"},
        "base": {"ref": "dev"},
        "head": {"sha": "4a9081d"},
    } | changes


def _rules(*names, app_id=15368):
    """What GitHub lists for dev: the required checks, reported by GitHub Actions, among rules of other types."""
    checks = [{"context": name, "integration_id": app_id} for name in names]
    return [
        {"type": "deletion"},
        {"type": "pull_request", "parameters": {"required_approving_review_count": 1}},
        {"type": "required_status_checks", "parameters": {"required_status_checks": checks}},
    ]


def _run(name, conclusion="success", run_id=1, app_id=15368):
    return {"id": run_id, "name": name, "conclusion": conclusion, "app": {"id": app_id}}


def _reasons(check, pull=None, rules=None, check_runs=None):
    """What stops the merge of commit 4a9081d. Anything not given is as it is when the merge should happen."""
    return check.reasons_to_wait(
        _pull() if pull is None else pull,
        _rules("Greenlight - CI checks", "Assigned to issue") if rules is None else rules,
        [_run("Greenlight - CI checks"), _run("Assigned to issue")] if check_runs is None else check_runs,
        "4a9081d",
    )


def test_the_apps_own_tested_commit_may_merge(skills_merge_check):
    assert _reasons(skills_merge_check) == []


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"user": {"login": "contributor"}}, "contributor opened it, not pesu-dev-gh-app[bot]"),
        ({"user": {"login": "dependabot[bot]"}}, "dependabot[bot] opened it, not pesu-dev-gh-app[bot]"),
        ({"state": "closed"}, "it is closed"),
        ({"draft": True}, "it is a draft"),
        ({"base": {"ref": "main"}}, "it targets main, not dev"),
        ({"head": {"sha": "0000000"}}, "it has moved on from 4a9081d"),
        ({"commits": 2}, "it has 2 commits, not 1"),
    ],
)
def test_anything_else_about_the_pull_request_waits(skills_merge_check, changes, reason):
    assert _reasons(skills_merge_check, pull=_pull(**changes)) == [reason]


@pytest.mark.parametrize(
    ("greenlight", "result"),
    [
        ([_run("Greenlight - CI checks", "failure")], "failure"),
        ([_run("Greenlight - CI checks", "cancelled")], "cancelled"),
        # Skipped is no pass: nothing was checked
        ([_run("Greenlight - CI checks", "skipped")], "skipped"),
        ([_run("Greenlight - CI checks", None)], "not finished"),
        ([], "missing"),
        # Another app's check of the same name does not count
        ([_run("Greenlight - CI checks", app_id=1)], "missing"),
    ],
)
def test_a_required_check_that_did_not_pass_waits(skills_merge_check, greenlight, result):
    check_runs = [*greenlight, _run("Assigned to issue")]

    assert _reasons(skills_merge_check, check_runs=check_runs) == [f"the check 'Greenlight - CI checks' is {result}"]


@pytest.mark.parametrize("newest_first", [True, False])
@pytest.mark.parametrize(
    ("older", "newer", "reasons"),
    [
        ("failure", "success", []),
        ("success", "failure", ["the check 'Greenlight - CI checks' is failure"]),
        ("success", None, ["the check 'Greenlight - CI checks' is not finished"]),
    ],
)
def test_only_the_latest_run_of_a_check_counts(skills_merge_check, older, newer, reasons, newest_first):
    runs = [_run("Greenlight - CI checks", older, run_id=1), _run("Greenlight - CI checks", newer, run_id=2)]
    check_runs = [_run("Assigned to issue"), *(reversed(runs) if newest_first else runs)]

    assert _reasons(skills_merge_check, check_runs=check_runs) == reasons


def test_every_required_check_has_to_pass(skills_merge_check):
    check_runs = [_run("Greenlight - CI checks"), _run("Assigned to issue", "failure")]

    assert _reasons(skills_merge_check, check_runs=check_runs) == ["the check 'Assigned to issue' is failure"]


def test_a_check_that_is_not_required_may_fail(skills_merge_check):
    check_runs = [_run("Greenlight - CI checks"), _run("Assigned to issue"), _run("preview", "failure")]

    assert _reasons(skills_merge_check, check_runs=check_runs) == []


def test_a_check_any_app_may_report_counts_from_any(skills_merge_check):
    rules = _rules("Greenlight - CI checks", app_id=None)

    assert _reasons(skills_merge_check, rules=rules, check_runs=[_run("Greenlight - CI checks", app_id=1)]) == []


@pytest.mark.parametrize("rules", [[], [{"type": "deletion"}], _rules()])
def test_no_required_checks_waits(skills_merge_check, rules):
    """Rules that could not be read must not look like rules that ask for nothing."""
    assert _reasons(skills_merge_check, rules=rules) == ["no required checks were found for dev"]


def test_every_reason_is_listed(skills_merge_check):
    pull = _pull(draft=True, commits=3)

    assert _reasons(skills_merge_check, pull=pull, check_runs=[_run("Assigned to issue")]) == [
        "it is a draft",
        "it has 3 commits, not 1",
        "the check 'Greenlight - CI checks' is missing",
    ]


@pytest.mark.parametrize(
    ("pull", "output", "message"),
    [
        (_pull(), "merge=true\n", "Pull request #294 may merge: every check dev requires passed on 4a9081d."),
        (_pull(draft=True), "merge=false\n", "::notice::Pull request #294 is not merged: it is a draft."),
    ],
)
def test_reports_the_decision_to_the_workflow(skills_merge_check, tmp_path, monkeypatch, capsys, pull, output, message):
    answers = {
        "pull": pull,
        "rules": _rules("Greenlight - CI checks"),
        "check-runs": {"check_runs": [_run("Greenlight - CI checks")]},
    }
    arguments = ["check", "--head", "4a9081d"]
    for name, answer in answers.items():
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(answer))
        arguments += [f"--{name}", str(path)]
    monkeypatch.setattr("sys.argv", arguments)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    (tmp_path / "output").write_text("same=true\n")

    assert skills_merge_check.main() == 0
    assert (tmp_path / "output").read_text() == "same=true\n" + output
    assert capsys.readouterr().out == message + "\n"
