"""Tests for .github/scripts/check_issue_assignment.py, the CI check that a PR's author is assigned to its issues."""

import http.client
import io
import json
import re
import urllib.error
from email.message import Message

import pytest

REPOSITORY = "pesu-dev/auth"
CONTRIBUTING_LINK = f"https://github.com/{REPOSITORY}/blob/dev/.github/CONTRIBUTING.md#-get-assigned-to-an-issue-first"


def _http_error(code, url="https://api.github.com/x"):
    return urllib.error.HTTPError(url, code, "error", Message(), None)


def _event(login="contributor", user_type="User", number=7):
    return {
        "repository": {"full_name": REPOSITORY},
        "pull_request": {"number": number, "user": {"login": login, "type": user_type}},
    }


def _issue(number, *assignees, repository=REPOSITORY):
    return {
        "number": number,
        "repository": {"nameWithOwner": repository},
        "assignees": {"nodes": [{"login": login} for login in assignees]},
    }


def _closing(*issues):
    """What the closing-issues query returns for a pull request that closes these issues."""
    return {"repository": {"pullRequest": {"closingIssuesReferences": {"nodes": list(issues)}}}}


class FakeGitHub:
    """Answers the check's API calls, and records them.

    Each closing-issues query takes the next of ``closing`` (the last one repeats); an exception there is raised.
    """

    def __init__(self, role="write", closing=(_closing(),), role_error=None):
        self.role = role
        self.closing = list(closing)
        self.role_error = role_error
        self.calls = []

    def get(self, path):
        self.calls.append(("get", path))
        if self.role_error:
            raise self.role_error
        return {"role_name": self.role}

    def graphql(self, query, variables):
        self.calls.append(("graphql", variables))
        answer = self.closing.pop(0) if len(self.closing) > 1 else self.closing[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


class Sleeps:
    """Records each wait instead of waiting."""

    def __init__(self):
        self.seconds = []

    def __call__(self, seconds):
        self.seconds.append(seconds)


@pytest.mark.parametrize(
    ("user_type", "role", "exempt"),
    [
        ("Bot", None, True),
        ("User", "admin", True),
        ("User", "maintain", True),
        ("User", "write", False),
        ("User", "triage", False),
        ("User", "read", False),
        ("User", None, False),  # a role the lookup could not find
        (None, "write", False),
    ],
)
def test_only_bots_and_maintainers_are_exempt(assignment_check, user_type, role, exempt):
    assert assignment_check.is_exempt(user_type, role) is exempt


@pytest.mark.parametrize(
    ("issues", "unassigned"),
    [
        ({10: ["someone", "Contributor"]}, []),  # logins are compared without case
        ({10: ["someone"]}, [10]),
        ({10: []}, [10]),
        ({10: ["contributor"], 11: ["someone"], 12: []}, [11, 12]),
        ({}, []),
    ],
)
def test_lists_the_issues_the_author_is_not_assigned_to(assignment_check, issues, unassigned):
    assert assignment_check.unassigned_issues("contributor", issues) == unassigned


def test_asks_github_for_the_issues_of_this_repository_the_pull_request_closes(assignment_check):
    github = FakeGitHub(
        closing=[
            _closing(_issue(12, "a", "b"), _issue(3, repository="other/repo"), _issue(5, repository="PESU-DEV/Auth"))
        ]
    )

    assert assignment_check.closing_issues(github, REPOSITORY, 7) == {12: ["a", "b"], 5: []}
    assert github.calls == [("graphql", {"owner": "pesu-dev", "name": "auth", "number": 7})]


def test_the_query_reads_every_link_github_allows(assignment_check):
    # GitHub allows 10 linked issues per pull request and 10 assignees per issue; asking for fewer would miss some
    assert all(int(count) >= 10 for count in re.findall(r"first: (\d+)", assignment_check.CLOSING_ISSUES_QUERY))
    assert "closingIssuesReferences" in assignment_check.CLOSING_ISSUES_QUERY


def test_passes_when_the_author_is_assigned(assignment_check):
    github = FakeGitHub(closing=[_closing(_issue(10, "contributor"), _issue(11, "someone", "contributor"))])

    passed, explanation = assignment_check.evaluate(_event(), github, Sleeps())

    assert passed
    assert explanation == "@contributor is assigned to #10, #11, which this pull request closes."
    assert github.calls == [
        ("get", f"repos/{REPOSITORY}/collaborators/contributor/permission"),
        ("graphql", {"owner": "pesu-dev", "name": "auth", "number": 7}),
    ]


def test_fails_when_the_author_is_not_assigned(assignment_check):
    github = FakeGitHub(closing=[_closing(_issue(10, "contributor"), _issue(11, "someone"))])

    passed, explanation = assignment_check.evaluate(_event(), github, Sleeps())

    assert not passed
    assert "- You are not assigned to #11." in explanation
    assert "#10" not in explanation
    assert "wait for a maintainer to assign it to you" in explanation
    assert "edit this pull request's description or re-run this check" in explanation
    assert CONTRIBUTING_LINK in explanation


def test_fails_when_the_pull_request_closes_no_issue_even_after_waiting(assignment_check):
    github = FakeGitHub(closing=[_closing()])
    sleeps = Sleeps()

    passed, explanation = assignment_check.evaluate(_event(), github, sleeps)

    assert not passed
    assert "does not say which issue it closes. Add `Closes #N` to its description" in explanation
    assert "under Development in the sidebar instead, re-run this check" in explanation
    assert CONTRIBUTING_LINK in explanation
    assert sleeps.seconds == [assignment_check.RETRY_DELAY_SECONDS]
    assert [call[0] for call in github.calls] == ["get", "graphql", "graphql"]


def test_asks_again_when_github_has_not_recorded_the_links_yet(assignment_check):
    github = FakeGitHub(closing=[_closing(), _closing(_issue(10, "contributor"))])
    sleeps = Sleeps()

    passed, _ = assignment_check.evaluate(_event(), github, sleeps)

    assert passed
    assert sleeps.seconds == [assignment_check.RETRY_DELAY_SECONDS]


@pytest.mark.parametrize(
    "error",
    [
        _http_error(502),
        urllib.error.URLError("down"),
        TimeoutError("slow"),
        http.client.IncompleteRead(b""),
        json.JSONDecodeError("bad", "", 0),
        pytest.param("GitHubError", id="graphql-errors"),
    ],
)
@pytest.mark.parametrize("when", ["first", "retry"])
def test_fails_with_a_message_when_github_cannot_be_asked(assignment_check, error, when):
    if error == "GitHubError":
        error = assignment_check.GitHubError("Something went wrong")
    closing = [error] if when == "first" else [_closing(), error]

    passed, explanation = assignment_check.evaluate(_event(), FakeGitHub(closing=closing), Sleeps())

    assert not passed
    assert explanation == (f"Could not ask GitHub which issues this pull request closes ({error}). Re-run this check.")


@pytest.mark.parametrize("role", ["admin", "maintain"])
def test_maintainers_pass_without_a_linked_issue(assignment_check, role):
    github = FakeGitHub(role=role)

    passed, explanation = assignment_check.evaluate(_event(), github, Sleeps())

    assert passed
    assert explanation == f"@contributor is a maintainer ({role}), so no assignment is needed."
    assert [call[0] for call in github.calls] == ["get"]


def test_bots_pass_without_any_lookup(assignment_check):
    github = FakeGitHub()

    passed, explanation = assignment_check.evaluate(_event(login="dependabot[bot]", user_type="Bot"), github)

    assert passed
    assert explanation == "@dependabot[bot] is a bot, so no assignment is needed."
    assert github.calls == []


@pytest.mark.parametrize(
    "error",
    [_http_error(404), _http_error(500), urllib.error.URLError("down"), TimeoutError("slow"), ValueError("bad")],
)
def test_a_failed_role_lookup_still_checks_the_assignment(assignment_check, capsys, error):
    github = FakeGitHub(role_error=error, closing=[_closing(_issue(10, "someone"))])

    passed, _ = assignment_check.evaluate(_event(), github, Sleeps())

    assert not passed
    assert "::warning::Could not look up contributor's role" in capsys.readouterr().out


@pytest.mark.parametrize("permission", [{}, {"role_name": None}, {"role_name": 3}])
def test_a_missing_role_counts_as_unknown(assignment_check, permission):
    class Answers:
        def get(self, path):
            return permission

    assert assignment_check.author_role(Answers(), REPOSITORY, "contributor") is None


@pytest.mark.parametrize("event", [{}, {"merge_group": {"head_sha": "abc"}}, {"pull_request": None}])
def test_other_events_pass_without_any_lookup(assignment_check, event):
    github = FakeGitHub()

    passed, explanation = assignment_check.evaluate(event, github)

    assert passed
    assert "the pull request was already checked" in explanation
    assert github.calls == []


class Opener:
    """Stands in for urlopen: records each request and answers with the given JSON, or raises the given error."""

    def __init__(self, answer=None, error=None):
        self.answer = answer
        self.error = error
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append((request, timeout))
        if self.error:
            raise self.error
        return io.BytesIO(json.dumps(self.answer).encode())


def test_get_reads_json_with_the_token(assignment_check):
    opener = Opener({"role_name": "write"})
    github = assignment_check.GitHub("secret-token", "https://api.example.com/", opener=opener)

    assert github.get("repos/o/r/collaborators/u/permission") == {"role_name": "write"}
    request, timeout = opener.requests[0]
    assert request.full_url == "https://api.example.com/repos/o/r/collaborators/u/permission"
    assert request.get_method() == "GET"
    assert request.get_header("Authorization") == "Bearer secret-token"
    assert request.get_header("Accept") == "application/vnd.github+json"
    assert timeout == 30


def test_without_a_token_no_authorization_is_sent(assignment_check):
    opener = Opener({})

    assignment_check.GitHub(None, opener=opener).get("repos/o/r")

    request, _ = opener.requests[0]
    assert request.full_url == "https://api.github.com/repos/o/r"
    assert not request.has_header("Authorization")


def test_get_raises_every_http_error(assignment_check):
    github = assignment_check.GitHub("t", opener=Opener(error=_http_error(404)))

    with pytest.raises(urllib.error.HTTPError):
        github.get("repos/o/r")


def test_graphql_posts_the_query_and_returns_its_data(assignment_check):
    opener = Opener({"data": {"viewer": {"login": "me"}}})
    github = assignment_check.GitHub("secret-token", graphql_url="https://api.example.com/graphql", opener=opener)

    assert github.graphql("query($n: Int!) { viewer { login } }", {"n": 1}) == {"viewer": {"login": "me"}}
    request, _ = opener.requests[0]
    assert request.full_url == "https://api.example.com/graphql"
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("Authorization") == "Bearer secret-token"
    assert json.loads(request.data) == {"query": "query($n: Int!) { viewer { login } }", "variables": {"n": 1}}


def test_graphql_raises_the_errors_github_answers_with(assignment_check):
    opener = Opener({"data": None, "errors": [{"message": "Could not resolve"}, {"message": "Also this"}]})

    with pytest.raises(assignment_check.GitHubError, match=r"^Could not resolve; Also this$"):
        assignment_check.GitHub("t", opener=opener).graphql("query { x }", {})


def _run_main(assignment_check, monkeypatch, tmp_path, event, github, summary=True, graphql_url=None):
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(event))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setenv("GITHUB_TOKEN", "secret-token")
    monkeypatch.delenv("GITHUB_API_URL", raising=False)
    if graphql_url:
        monkeypatch.setenv("GITHUB_GRAPHQL_URL", graphql_url)
    else:
        monkeypatch.delenv("GITHUB_GRAPHQL_URL", raising=False)
    if summary:
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    else:
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    made = []

    def make_github(*args):
        made.append(args)
        return github

    monkeypatch.setattr(assignment_check, "GitHub", make_github)
    result = assignment_check.main()
    return result, made


def test_main_passes_and_writes_the_summary(assignment_check, monkeypatch, tmp_path, capsys):
    github = FakeGitHub(closing=[_closing(_issue(10, "contributor"))])

    result, made = _run_main(assignment_check, monkeypatch, tmp_path, _event(), github)

    assert result == 0
    assert made == [("secret-token", "https://api.github.com", "https://api.github.com/graphql")]
    assert capsys.readouterr().out.startswith("✅ @contributor is assigned to #10")
    summary = (tmp_path / "summary.md").read_text()
    assert summary.startswith("## ✅ Assigned to issue\n\n@contributor is assigned to #10")


def test_main_fails_and_writes_the_summary(assignment_check, monkeypatch, tmp_path, capsys):
    github = FakeGitHub(closing=[_closing(_issue(10, "someone"))])

    result, _ = _run_main(assignment_check, monkeypatch, tmp_path, _event(), github)

    assert result == 1
    assert capsys.readouterr().out.startswith("❌ @contributor, contributors work only on issues")
    assert (tmp_path / "summary.md").read_text().startswith("## ❌ Assigned to issue")


def test_main_uses_the_runner_s_graphql_url_and_skips_a_missing_summary(
    assignment_check, monkeypatch, tmp_path, capsys
):
    result, made = _run_main(
        assignment_check,
        monkeypatch,
        tmp_path,
        {"merge_group": {}},
        FakeGitHub(),
        summary=False,
        graphql_url="https://ghe.example.com/api/graphql",
    )

    assert result == 0
    assert made[0][2] == "https://ghe.example.com/api/graphql"
    assert "already checked" in capsys.readouterr().out
    assert not (tmp_path / "summary.md").exists()


def test_the_message_links_a_heading_contributing_has(assignment_check, repository_root):
    contributing = (repository_root / ".github" / "CONTRIBUTING.md").read_text()
    headings = re.findall(r"^#+ (.+)$", contributing, re.MULTILINE)
    # GitHub's anchors: lowercase, punctuation and emoji dropped, each space a hyphen
    anchors = {re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-") for heading in headings}

    assert assignment_check.CONTRIBUTING_ANCHOR in anchors
