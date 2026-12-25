# Development

How to set up a development environment, run the application, and work with the tooling. The contribution workflow and
rules are in [CONTRIBUTING.md](../.github/CONTRIBUTING.md); testing is in [testing.md](testing.md).

## Environment setup

This section provides instructions for setting up your development environment to work on the project. We recommend
using a package manager like [`uv`](https://docs.astral.sh/uv/) to manage dependencies and avoid conflicts with other
projects.

### Prerequisites

- Python 3.14 or higher
- Git
- Docker

### Setting Up Your Environment

Install every dependency group:

```bash
uv sync --all-groups
```

### Set Up Environment Variables

1. **Copy the example environment file to create your own:**

   ```bash
   cp .env.example .env
   ```

1. **Configure your test credentials:**
   Open the `.env` file and replace the example values with the details of a PESU Academy account you can test with.
   Each variable is documented in `.env.example`. There is a `TEST_*` variable for every profile field, and the live
   tests compare each one exactly with what the API returns for that account. Leave a variable empty when the account
   has no value for that field (for example `TEST_MIDDLE_NAME`, or `TEST_SEMESTER` and `TEST_SECTION` if the account
   has graduated), since the API then returns `null`. CI reads the same variables from the repository's
   secrets, where such a field simply has no secret. The file is gitignored: never commit it or paste its values anywhere.

### Installing the pre-commit hooks

We use pre-commit hooks to ensure code quality and consistency. These will automatically run checks before you commit
your code. Install the pre-commit hooks by running:

```bash
uv run pre-commit install
```

## Running the application

You can run the application using the same instructions as in the [README.md](../README.md) file. To ensure parity with
production, we recommend testing the app both locally and inside Docker. See the [README.md](../README.md) for Docker
instructions. The container runs as an unprivileged user (`UID 10001:10001`) with read-only application files.

The API Explorer at `/` is served directly from `app/templates/playground.html`, which holds its HTML, styles and
scripts. It needs no frontend build step or third-party UI dependencies.

The [rate limits](architecture.md#rate-limits) apply locally too: past 20 requests a minute, or 5 failed logins for one
username, `/authenticate` answers `429`. To try many requests by hand, start the app with them off:
`PESU_AUTH_IP_RATE_LIMIT=0 PESU_AUTH_USERNAME_FAILURE_LIMIT=0 uv run python -m app.app`.

### Configuration

| Setting                                     | Default       | What it does                                                                                               |
| ------------------------------------------- | ------------- | ---------------------------------------------------------------------------------------------------------- |
| `--host`                                    | `0.0.0.0`     | The address to listen on                                                                                   |
| `--port`                                    | `5000`        | The port to listen on. Also read from `PORT`; `--port` wins when both are set                              |
| `--debug`                                   | off           | Logs at `DEBUG` instead of `INFO`, and reloads the app when a file changes                                 |
| `METRICS_TOKEN`                             | unset         | Requires this bearer token on `/metrics` (see [metrics.md](metrics.md))                                    |
| `PESU_AUTH_ENVIRONMENT`                     | `development` | The environment `/health` reports: `development`, `staging` or `production`. Any other value fails startup |
| `PESU_AUTH_IP_RATE_LIMIT`                   | `20`          | `/authenticate` requests allowed per client IP address in each window. `0` turns the limit off             |
| `PESU_AUTH_IP_RATE_WINDOW_SECONDS`          | `60`          | The window for `PESU_AUTH_IP_RATE_LIMIT`, in seconds                                                       |
| `PESU_AUTH_USERNAME_FAILURE_LIMIT`          | `5`           | Failed logins (`401`s) allowed per username in each window. `0` turns the limit off                        |
| `PESU_AUTH_USERNAME_FAILURE_WINDOW_SECONDS` | `900`         | The window for `PESU_AUTH_USERNAME_FAILURE_LIMIT`, in seconds                                              |
| `PESU_AUTH_TRUSTED_PROXIES`                 | unset         | Proxies in front of the app that append to `X-Forwarded-For`. Required in `staging` and `production`       |

The rate-limit settings are whole numbers: a window of at least 1, the others at least 0. Any other value, blank
included, fails startup with the variable's name. They are read once, when the app starts. The rate limits are
explained in [architecture.md](architecture.md#rate-limits).

`PESU_AUTH_TRUSTED_PROXIES` says where the client's address is: with it set to N, the Nth entry of `X-Forwarded-For`
from the right ([architecture.md](architecture.md#finding-the-clients-address)). Unset or `0`, it is the peer address,
which is right when nothing stands in front of the app. The hosted environments need `3`
([deployment.md](deployment.md#environment-variables)), and the app refuses to start in `staging` or
`production` without it. Behind one reverse proxy of your own that appends to `X-Forwarded-For`, such as nginx with
`proxy_add_x_forwarded_for`, use `1`.

The application reads nothing else from the environment. `.env` is only read by the tests and the benchmarks, so a bad
rate-limit setting left in `.env` stops the tests from importing the app.

## Coding agents

This repository is set up for coding agents (Codex, Claude Code, Copilot, Cursor, Gemini and
others). Their instructions, skills and roles come from
[pesu-dev/skills](https://github.com/pesu-dev/skills), mounted as a git submodule at
`.agents/pesudev-skills`. `AGENTS.md` and `.agents/skills` are links into it: the two provider-neutral
locations agents read. `.claude/skills` links to `.agents/skills` as well, because Claude Code reads `AGENTS.md`
but loads skills from `.claude/skills`, not `.agents/skills`.

Clone with the submodule, or the links point at nothing and agents see no instructions:

```bash
git clone --recurse-submodules https://github.com/pesu-dev/auth.git
# already cloned without it:
git submodule update --init
```

A clone made from a fork, before pull requests moved to branches of this repository, has the fork as `origin` and this
repository as `upstream`. Point `origin` at this repository instead:

```bash
git remote rename origin fork && git remote rename upstream origin
git fetch origin && git branch -u origin/dev dev
```

If the clone has no `upstream` remote, run `git remote add origin https://github.com/pesu-dev/auth.git` instead of the
second rename.

On Windows, turn on Developer Mode and run `git config --global core.symlinks true` before cloning,
so the links are checked out as links.

Do not edit `AGENTS.md`, `.agents/` or `.claude/skills` here: open a pull request against
pesu-dev/skills instead. When one that changes its `auth/` folder merges, pesu-dev/skills starts the
*Update agent skills* workflow (`.github/workflows/update_skills.yml`), which opens a pull request here
that updates the submodule, or updates the one already open. When its CI passes, the workflow merges
it: the change was reviewed in pesu-dev/skills, so nobody has to approve it again.

- **CI failed:** the pull request stays open. Re-running CI until it passes merges it.
- **To hold one:** convert it to a draft. Once it is ready for review again, start the workflow by hand.
- **To undo one:** revert the change in pesu-dev/skills, which updates the submodule here again. A revert
  here lasts only until the next change there.

To start it by hand, which opens, updates or merges the pull request, whichever is due:

```bash
gh workflow run update_skills.yml --repo pesu-dev/auth --ref dev
```

Dependabot checks for updates on weekdays as well, in case that workflow did not run, and its pull
requests wait for a maintainer. If the workflow's is still open by then, Dependabot opens a second one
with the same update. Get the workflow's merged, and Dependabot closes its own once `dev` has the
commit. If Dependabot's was merged first, start the workflow by hand: it rebuilds its pull request if
there is a newer commit, and otherwise says there is nothing to do, and you can close the pull request.

In GitHub Copilot, each role (planner, implementer, reviewer and so on) is also a custom agent you
can pick from the agent picker or assign an issue to. They live in `.github/agents/`, which is
generated from the roles in the submodule: do not edit it by hand. When a submodule update adds or
removes a role, or changes one's frontmatter, the `sync-agents` pre-commit hook fails until they are
regenerated. The *Update agent skills* workflow does that in its pull request. In any other, run this
and commit the result:

```bash
uv run python scripts/sync_agents.py
```

Dependabot's submodule pull requests cannot do that themselves. If one fails `sync-agents`, start the
*Update agent skills* workflow, whose pull request replaces it.

Neither the workflow's nor Dependabot's submodule pull requests need a version bump, as long as they
change only `.agents/` and `.github/`, which no image is built from. One you open yourself does.

To hand an issue to Copilot's cloud agent, assign it here: the agent opens its pull request from a
`copilot/` branch of this repository, which is a pull request like any other. A maintainer may need
to approve its workflow runs before CI starts.

## Code quality

We enforce code quality and correctness using `pre-commit`, which runs formatters, linters, upgrade checks, and the test
suite automatically before every commit.

### Pre-commit Hooks

The following checks are enforced:

- ✅ `ruff` for linting and formatting (with auto-fix), running from `uv.lock` so it is the same version as CI
- ✅ `mypy` with the pydantic plugin, to check that the type annotations are true: strict in `app/`, `scripts/` and
  `.github/scripts/`, and in `tests/` checking the code without asking for annotations, which tests leave out. It
  also runs from `uv.lock`, and is configured in `pyproject.toml`'s `[tool.mypy]`; run it alone with
  `uv run --all-groups mypy`
- ✅ `uv-lock` to check that `uv.lock` matches `pyproject.toml`
- ✅ `mdformat` to format Markdown files (with GFM support)
- ✅ `end-of-file-fixer`, `trailing-whitespace`, `check-yaml`, `check-toml`, `check-added-large-files` for formatting
- ✅ `check-symlinks` to catch broken links such as `AGENTS.md`; it also fails until the submodule is checked out
- ✅ `name-tests-test` to enforce test naming conventions
- ✅ `debug-statements` to prevent committed debugger calls, such as `pdb` or `breakpoint()`
- ✅ `sync-agents` to check that `.github/agents/` matches the roles in the agent submodule
- ✅ `export-openapi` to check that `openapi.json` matches the API (see [below](#updating-openapijson))
- ✅ A local `pytest` hook that runs the full test suite

CI runs the same hooks in the `Pre-commit hooks` job, except `pytest`, because the tests run in the
`Test suite & coverage` job. A PR that passes `uv run pre-commit run --all-files` locally also passes that job.

> [!WARNING]
> You will not be able to commit code that fails these checks.

### Checks that only run in CI

A few checks require the PR itself or Docker and cannot be run as pre-commit hooks. Here is how to run each one
locally:

- **Assigned to issue:** asks GitHub which issues the PR closes (those its description names with `Closes #N`,
  `Fixes #N` or `Resolves #N`, and those linked under Development in its sidebar), and verifies there is at least one
  and the PR's author is assigned to each. Maintainers (the `admin` and `maintain` roles) and bots are exempt, and
  merge queue runs pass at once. It is its own workflow, `.github/workflows/assignment_check.yml`, so editing a
  description re-runs only this check. To check an open PR:

  ```bash
  gh api repos/pesu-dev/auth/pulls/<number> --jq '{pull_request: ., repository: .base.repo}' > /tmp/event.json
  GITHUB_EVENT_PATH=/tmp/event.json GITHUB_TOKEN=$(gh auth token) python3 .github/scripts/check_issue_assignment.py
  ```

- **PR source checker:** verifies the PR comes from a branch of this repository (not a fork) other than `dev` or `main`,
  and targets `dev`. There is nothing to run; just open the PR that way.

- **Version check:** verifies the version in `pyproject.toml` was bumped relative to `dev`, unless the pull request is
  Dependabot's or the *Update agent skills* workflow's and touches only `.agents/` and `.github/` (see
  [Coding agents](#coding-agents)). It finds the pull request's author and changed files on every run, so this also
  holds in the merge queue and on the push to `dev` after the merge. To run it for your own pull request:

  ```bash
  git fetch origin
  git show origin/dev:pyproject.toml > /tmp/base_pyproject.toml
  python3 .github/scripts/check_version_bump.py --base-pyproject /tmp/base_pyproject.toml \
    --head-pyproject pyproject.toml --head-lock uv.lock --base-ref dev
  ```

- **Client libraries:** generates, checks, tests and builds the libraries in `clients/`, on the oldest and newest
  version of Python each supports. [Client libraries](#client-libraries) has the commands.

- **Build image on PR, and Container security & smoke test:** CI builds the image and checks that the container
  runs as UID 10001. It polls `/health` every second for up to 60 seconds, then waits up to another 60 seconds for
  Docker to report `healthy`. CI prints the container logs on failure and stops the container after either outcome.

  ```bash
  docker build . --tag pesu-auth-test
  docker run --rm pesu-auth-test id -u          # prints 10001
  docker run --rm --name pesu-auth-smoke -p 127.0.0.1:5000:5000 pesu-auth-test
  ```

  In another terminal, check that `/health` responds and Docker reports `healthy`:

  ```bash
  curl --fail http://127.0.0.1:5000/health
  docker inspect --format '{{.State.Health.Status}}' pesu-auth-smoke
  ```

  Docker probes every second while the container starts, so it usually prints `healthy` within a few seconds. If it
  still reports `starting`, repeat the second command until it prints `healthy` or a minute has passed. To check the
  port Render uses, start the container with `-e PORT=10000 -p 127.0.0.1:10000:10000` instead, and use port 10000.
  The first terminal shows the container logs. Press Ctrl+C there to stop and remove the container.

## Documenting a route

Every route in the OpenAPI schema needs a tag, a docstring (which becomes its description) and a module in `app/docs/`
holding an `ApiDocs` with an example for each response it can give, including a success and a `500`. The route passes
them in with `responses=` and, for a request body, `openapi_extra=`. `tests/unit/test_openapi_docs.py` fails if any of
this is missing or an example does not match its model, and `tests/unit/test_openapi_contract.py` checks that the real
responses match what is documented.

The API Explorer and Swagger UI are built from `/openapi.json`, so a documented route appears in both with no other
changes. Add the route to the endpoint table and its own section in the README too.

### Updating openapi.json

`openapi.json` at the root of the repository is a copy of the schema, so that a pull request that changes the API shows
the change in its diff. It is generated: do not edit it by hand. When you change a route, a model or an example, or
upgrade FastAPI or pydantic, the `export-openapi` pre-commit hook fails if the file is out of date. Run this, check that
the diff shows only what you meant to change, and commit the file:

```bash
uv run python scripts/export_openapi.py
```

If the file conflicts with `dev`, do not merge the JSON by hand: resolve the other files, run the command, which replaces
the whole file, then stage it and finish the rebase or merge.

The file has `0.0.0` in place of the version, because every pull request raises the version and would otherwise change the
file. The running API reports its real version in `/openapi.json`.

## Client libraries

`clients/python` is a Python client for the API. It is a package of its own, with its own `pyproject.toml`, `uv.lock`
and environment, and supports Python 3.11, which is older than what the service needs. Its types are generated from
`openapi.json` into a file git ignores; the calls and the errors, in `_client.py` and `_errors.py`, are written by hand.

A change to the API usually needs nothing here: CI generates the types again, and the *Client libraries* check fails if
the change breaks a client. To run what it runs, which needs no credentials and never calls PESU Academy:

```bash
cd clients/python
uv sync
uv run python generate.py      # again after every change to openapi.json
uv run mypy
uv run pytest --cov            # the gate is 100% here too
```

The repository's own pre-commit hooks lint and format the client, but do not type-check or test it. When you change its
dependencies, run `uv lock` in `clients/python`.

- **Errors get their class from the HTTP status**, so a new error code needs no change. A new status does: add it to
  `ERRORS_BY_STATUS`, and to the table in `test_each_documented_error_has_its_class`.
- **Responses are not validated.** An installed client has to accept a field or a value the API adds later.
- **The password must never end up in an error or a log.** An error the HTTP library raises holds the request, so the
  client raises its own instead, without a reference to the original. Redirects are not followed.
- The version stays `0.0.0` in the repository. The build sets it to the service's version.

## Adding an error type

Subclass `PESUAcademyError` in `app/exceptions/`, with the status code and a fixed message as defaults, and raise it
with the specifics in `detail=`. Give it a `code` of its own, added to `ErrorCode` in `app/exceptions/base.py`, to the
README's [Errors](../README.md#errors) table and to `ERROR_CODES` in `tests/unit/conftest.py`. Choose it with care:
callers branch on it, so it can never be renamed or reused. The existing handler renders it and counts it in
`errors_total` under its class name. Document the response in the route's `app/docs/` module and in the README's
response table, and add it to the error table in [architecture.md](architecture.md) and the `errors_total` row in
[metrics.md](metrics.md). If it sets a header, as `Retry-After` on a `429` or `503`, document the header in the
response's `headers` too. A status no route answered before also needs a name in `statusNames` in
`app/templates/playground.html`, or the Explorer labels it only "Response", and a class in each
[client library](#client-libraries), whose tests fail until it has one.

## Adding a profile field

Read it in the model for its block in `app/models/upstream.py`, return it from `PESUAcademy._build_profile`, and add it
to `ProfileField` and `ProfileModel` in `app/models/profile.py`, whose descriptions become the Swagger docs. Add it to
both full-profile examples in `app/docs/authenticate.py` and to the README's `ProfileObject` table, and to the fixture
payloads and `FULL_PROFILE` in `tests/conftest.py`, with the type PESU sends it as; tests check that each lists every
field, in order, and the live shape test checks the payloads against PESU (see
[testing.md](testing.md#tests-that-need-credentials)).

For the live tests, give a new field a `TEST_*` variable named after it (`TEST_BRANCH_SHORT_CODE` for
`branchShortCode`) in `.env.example` and in `PROFILE_VARIABLES` in `tests/conftest.py`, so they compare it with the test
account's real value; a unit test fails until every field has one. If the field is an integer, also list it in
`INTEGER_FIELDS` there. Add the variable to the test job's `env` in `.github/workflows/ci_checks.yml`, and ask a
maintainer to add the matching repository secret.
