#!/usr/bin/env python3
"""Check that a pull request's author is assigned to every issue the pull request closes.

Used by .github/workflows/assignment_check.yml. Contributors ask for an issue and wait to be assigned before
working on it, so two people never build the same thing. This asks GitHub which issues of this repository the pull
request closes, the same list GitHub closes on merge: issues named with a closing keyword such as ``Closes #12`` in
its description, and issues linked under Development in its sidebar. It fails unless the pull request closes at
least one, and its author is assigned to each. GitHub keeps that list only for pull requests to the default branch,
which ``dev`` is and every pull request here targets. Maintainers (the ``admin`` and ``maintain`` roles) and bots
are exempt: a bot only opens pull requests that a maintainer set it up to open.

Only the author and the number are read from the event payload (``$GITHUB_EVENT_PATH``); the untrusted title and
body never are, so nothing of theirs can reach a shell. Anything other than a pull request event, such as a merge
queue run, passes straight away, since the pull request itself was already checked.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

EXEMPT_ROLES = frozenset({"admin", "maintain"})
CONTRIBUTING_ANCHOR = "-get-assigned-to-an-issue-first"
# GitHub records a new or edited pull request's links about a second later, so an empty list is asked for again
RETRY_DELAY_SECONDS = 10
# GitHub allows at most 10 issues linked to a pull request and 10 assignees on an issue
CLOSING_ISSUES_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      closingIssuesReferences(first: 25) {
        nodes {
          number
          repository { nameWithOwner }
          assignees(first: 25) { nodes { login } }
        }
      }
    }
  }
}
"""


class GitHubError(Exception):
    """GitHub answered a GraphQL query with errors."""


# What a call to GitHub can fail with: HTTP and network errors, a cut-off response, bad JSON, and GraphQL errors
LOOKUP_ERRORS = (OSError, http.client.HTTPException, ValueError, GitHubError)


class GitHub:
    """The two kinds of GitHub API call the check makes."""

    def __init__(
        self,
        token: str | None,
        api_url: str = "https://api.github.com",
        graphql_url: str = "https://api.github.com/graphql",
        opener: Callable[..., Any] = urllib.request.urlopen,
    ) -> None:
        """Set up the calls.

        Args:
            token (str | None): The token to authenticate with.
            api_url (str): The REST API's base URL.
            graphql_url (str): The GraphQL endpoint.
            opener (Callable[..., Any]): What opens each request; tests replace it.
        """
        self.token = token
        self.api_url = api_url.rstrip("/")
        self.graphql_url = graphql_url
        self.opener = opener

    def _send(self, request: urllib.request.Request) -> dict[str, Any]:
        """Send one request, authenticated, and read its JSON answer, which is an object for every call made here."""
        request.add_header("Accept", "application/vnd.github+json")
        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        with self.opener(request, timeout=30) as response:
            answer: dict[str, Any] = json.load(response)
            return answer

    def get(self, path: str) -> dict[str, Any]:
        """Read one REST resource.

        Args:
            path (str): The resource's path, such as ``repos/o/r/collaborators/u/permission``.

        Returns:
            dict[str, Any]: The resource. Any failure, a 404 included, is raised.
        """
        return self._send(urllib.request.Request(f"{self.api_url}/{path}"))

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        """Run one GraphQL query.

        Args:
            query (str): The query.
            variables (dict[str, Any]): Its variables.

        Returns:
            dict[str, Any]: The answer's ``data``.

        Raises:
            GitHubError: If GitHub answered with errors.
        """
        body = json.dumps({"query": query, "variables": variables}).encode()
        request = urllib.request.Request(self.graphql_url, data=body, method="POST")
        request.add_header("Content-Type", "application/json")
        answer = self._send(request)
        if answer.get("errors"):
            raise GitHubError("; ".join(str(error.get("message")) for error in answer["errors"]))
        data: dict[str, Any] = answer["data"]
        return data


def is_exempt(user_type: str | None, role: str | None) -> bool:
    """Decide whether an author needs no assignment.

    Args:
        user_type (str | None): The author's account type, as GitHub sends it (``User`` or ``Bot``).
        role (str | None): The author's role on the repository, or None if it could not be found.

    Returns:
        bool: True for bots and maintainers. An unknown role is not exempt, so a failed lookup only makes the
        check stricter.
    """
    return user_type == "Bot" or role in EXEMPT_ROLES


def author_role(github: GitHub, repository: str, login: str) -> str | None:
    """Look up the author's role on the repository.

    Args:
        github (GitHub): The API calls.
        repository (str): The repository, as ``owner/name``.
        login (str): The author's login.

    Returns:
        str | None: ``admin``, ``maintain``, ``write`` and so on, or None if the lookup failed.
    """
    try:
        permission = github.get(f"repos/{repository}/collaborators/{login}/permission")
    except LOOKUP_ERRORS as error:
        print(f"::warning::Could not look up {login}'s role ({error}); checking the assignment anyway.")
        return None
    role = permission.get("role_name")
    return role if isinstance(role, str) else None


def closing_issues(github: GitHub, repository: str, number: int) -> dict[int, list[str]]:
    """Ask GitHub which issues of this repository a pull request closes.

    Args:
        github (GitHub): The API calls.
        repository (str): The repository, as ``owner/name``; issues of other repositories are left out.
        number (int): The pull request's number.

    Returns:
        dict[int, list[str]]: Each issue's number, with the logins assigned to it, in GitHub's order.
    """
    owner, name = repository.split("/", 1)
    data = github.graphql(CLOSING_ISSUES_QUERY, {"owner": owner, "name": name, "number": number})
    return {
        issue["number"]: [assignee["login"] for assignee in issue["assignees"]["nodes"]]
        for issue in data["repository"]["pullRequest"]["closingIssuesReferences"]["nodes"]
        if issue["repository"]["nameWithOwner"].lower() == repository.lower()
    }


def unassigned_issues(author: str, issues: dict[int, list[str]]) -> list[int]:
    """List the issues the author is not assigned to.

    Args:
        author (str): The pull request author's login.
        issues (dict[int, list[str]]): Each issue the pull request closes, with the logins assigned to it.

    Returns:
        list[int]: The numbers of the issues the author is not assigned to; logins are compared without case.
    """
    return [number for number, assignees in issues.items() if author.lower() not in {a.lower() for a in assignees}]


def evaluate(event: dict[str, Any], github: GitHub, sleep: Callable[[float], None] = time.sleep) -> tuple[bool, str]:
    """Check one event's pull request.

    Args:
        event (dict[str, Any]): The event payload.
        github (GitHub): The API calls.
        sleep (Callable[[float], None]): Waits before asking again; tests replace it.

    Returns:
        tuple[bool, str]: Whether the check passes, and the explanation to print and summarise.
    """
    pull_request = event.get("pull_request")
    if not pull_request:
        return True, "Not a pull request event (a merge queue run, for example): the pull request was already checked."

    repository = event["repository"]["full_name"]
    author = pull_request["user"]["login"]
    user_type = pull_request["user"].get("type")
    role = None if user_type == "Bot" else author_role(github, repository, author)
    if is_exempt(user_type, role):
        who = "a bot" if user_type == "Bot" else f"a maintainer ({role})"
        return True, f"@{author} is {who}, so no assignment is needed."

    try:
        issues = closing_issues(github, repository, pull_request["number"])
        if not issues:
            sleep(RETRY_DELAY_SECONDS)
            issues = closing_issues(github, repository, pull_request["number"])
    except LOOKUP_ERRORS as error:
        return False, f"Could not ask GitHub which issues this pull request closes ({error}). Re-run this check."

    contributing = f"https://github.com/{repository}/blob/dev/.github/CONTRIBUTING.md#{CONTRIBUTING_ANCHOR}"
    if not issues:
        return False, (
            f"This pull request does not say which issue it closes. Add `Closes #N` to its description, and make "
            f"sure you're assigned to that issue. (If you link the issue under Development in the sidebar instead, "
            f"re-run this check afterwards.) See {contributing}."
        )

    if missing := unassigned_issues(author, issues):
        lines = "\n".join(f"- You are not assigned to #{number}." for number in missing)
        return False, (
            f"@{author}, contributors work only on issues they are assigned to, so that two people never build the "
            f"same thing:\n\n{lines}\n\n"
            f"Comment on the issue to ask for it, and wait for a maintainer to assign it to you. Once you are "
            f"assigned, edit this pull request's description or re-run this check. See {contributing}."
        )

    closed = ", ".join(f"#{number}" for number in issues)
    return True, f"@{author} is assigned to {closed}, which this pull request closes."


def main() -> int:
    """Check the pull request in ``$GITHUB_EVENT_PATH`` and report the result.

    Returns:
        int: 0 if the check passes, 1 if it fails.
    """
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    github = GitHub(
        os.environ.get("GITHUB_TOKEN"),
        os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        os.environ.get("GITHUB_GRAPHQL_URL", "https://api.github.com/graphql"),
    )
    passed, explanation = evaluate(event, github)

    print(("✅ " if passed else "❌ ") + explanation)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a") as handle:
            handle.write(f"## {'✅' if passed else '❌'} Assigned to issue\n\n{explanation}\n")
    return 0 if passed else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())  # pragma: no cover
