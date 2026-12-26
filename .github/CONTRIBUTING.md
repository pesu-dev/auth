# 🤝 Contributing to auth

Thank you for your interest in contributing to auth! This document covers how to contribute, and the rules and
policies contributions follow. How the service works, and how it is developed, tested and deployed, is documented in [`docs/`](../docs).

<details>
<summary>📚 Table of Contents</summary>

- [🤝 Contributing to auth](#-contributing-to-auth)
- [🚧 Getting Started](#-getting-started)
  - [🌐 Deployment Environment](#-deployment-environment)
  - [🔄 Development Workflow](#-development-workflow)
- [🛠️ Development Environment Setup](#-development-environment-setup)
- [🤖 Coding Agents](#-coding-agents)
- [🧪 Testing and Code Quality](#-testing-and-code-quality)
- [🚀 Submitting Changes](#-submitting-changes)
  - [🔀 Create a Branch](#-create-a-branch)
  - [✏️ Make and Commit Changes](#-make-and-commit-changes)
  - [🔢 Bump the Version](#-bump-the-version)
  - [📤 Push and Open a Pull Request](#-push-and-open-a-pull-request)
- [❓ Need Help?](#-need-help)
- [🔐 Security](#-security)
- [✨ Code Style Guide](#-code-style-guide)
  - [✅ General Guidelines](#-general-guidelines)
  - [📝 Docstrings & Comments](#-docstrings--comments)
- [🏷️ GitHub Labels](#-github-labels)
- [🧩 Feature Suggestions](#-feature-suggestions)
- [📄 License](#-license)

</details>

## 🚧 Getting Started

Contributors work in this repository itself: clone it, push your work to a branch of your own, and open a pull request
from that branch. Your changes stay out of `dev` until they are reviewed and merged. Forks are not accepted.

To push branches here, you need write access to the repository. Ask the maintainers in the `#pesu-auth` channel on
PESU Discord to add you to the developer team.

### 🌐 Deployment Environment

We maintain two deployment environments:

- **Staging**: https://pesuauth-dev.onrender.com - [Status Page](https://6ns95sgb.status.cron-job.org/)
- **Production**: https://pesuauth.onrender.com - [Status Page](https://xzlk85cp.status.cron-job.org/)

Merges to `dev` deploy to staging automatically. Production is deployed manually by maintainers, after the change has
been validated on staging. Every pull request also gets its own preview at
`https://pesuauth-dev-pr-<number>.onrender.com` while it is open; it runs unreviewed code, so never sign in to it with
your own PESU Academy credentials. How all of this works is described in [docs/deployment.md](../docs/deployment.md).

### 🔄 Development Workflow

The standard workflow for contributing is as follows:

1. Find an issue to work on, comment on it to ask for it, and wait until a maintainer assigns it to you (see
   [Get Assigned to an Issue First](#-get-assigned-to-an-issue-first)).
1. Clone the repository to your local machine with `--recurse-submodules` (see [Coding Agents](#-coding-agents)).
1. Create a new branch for your feature or bug fix from the latest `dev`.
1. Make your changes and commit them with clear, descriptive messages.
1. Push your branch to the repository.
1. Create a Pull Request (PR) from your branch against the `dev` branch (not `main`).
1. Wait for review and feedback from the maintainers, address any comments or suggestions.
1. Once approved, your changes will be merged into the `dev` branch and deployed to staging for testing.
1. Once merged into `dev` and CI passes, deployment to staging is triggered automatically.
1. Production deployment is performed manually by authorized maintainers after successful staging validation.

> [!WARNING]
> Please note that you will not be able to push directly to either the `dev` or `main` branches of the repository. All
> PRs must be raised from your own feature branch in this repository and target the `dev` branch. CI fails PRs from a
> fork, from `dev` or `main`, or to any branch other than `dev`. Only push to your own branches.

### 🙋 Get Assigned to an Issue First

Work only on an issue you are assigned to, so that two people never build the same thing. Comment on the issue to ask
for it, and wait for a maintainer to assign it to you before you write any code. If what you want to change has no
issue yet, open one first.

Your pull request must name the issue it closes: write `Closes #123` (or `Fixes`, `Resolves`) in its description,
once for each issue, or link the issue under **Development** in the pull request's sidebar. The **Assigned to issue**
check asks GitHub which issues the pull request closes, and fails if it closes none, or if you are not assigned to
every one. Once you are assigned, edit the description or re-run the check; linking an issue in the sidebar does not
re-run it. Maintainers and bots, such as Dependabot and Copilot's cloud agent, are exempt.

## 🛠️ Development Environment Setup

You need Python 3.14 or higher, [`uv`](https://docs.astral.sh/uv/), Git and Docker. In your clone of the repository:

```bash
uv sync --all-groups
cp .env.example .env           # then fill in the TEST_* variables for the live tests
uv run pre-commit install
```

The full setup, what each variable means and how to run the app are in
[docs/development.md](../docs/development.md).

## 🤖 Coding Agents

This repository is set up for coding agents. Their instructions, skills and roles come from
[pesu-dev/skills](https://github.com/pesu-dev/skills), mounted as a git submodule at `.agents/pesudev-skills`, so clone
with `--recurse-submodules`.

- Do not edit `AGENTS.md`, `.agents/` or `.claude/skills` (a link to `.agents/skills`) here: open a pull request
  against pesu-dev/skills instead.
- Do not edit `.github/agents/` by hand: it is generated from the roles by `uv run python scripts/sync_agents.py`.
- To hand an issue to Copilot's cloud agent, assign it here. Copilot opens its pull request from a branch of this
  repository, and a maintainer may need to approve its workflow runs.

How the submodule, its automatic updates and the generated agents work is described in
[docs/development.md](../docs/development.md#coding-agents).

## 🧪 Testing and Code Quality

- Every commit must pass the pre-commit hooks, which run the linters, formatters and the full test suite. You will not
  be able to commit code that fails them, and CI runs the same hooks.
- Add tests with every feature and bug fix. Coverage is measured over every Python file outside `tests/`, counting
  branches, and the gate is **100%**.
- When you change the API, regenerate `openapi.json` with `uv run python scripts/export_openapi.py` and commit it. Do not
  edit it by hand.
- Never let a unit test reach PESU Academy; use the fixtures in `tests/unit/conftest.py`.
- CI runs the live tests on every pull request. If you have a PESU Academy account to test with, run them locally too
  before you push a change to how the service talks to PESU Academy.
- Every live test run and benchmark makes real logins to PESU Academy: run them when you need them, not in a loop, and
  never alongside each other.
- A live test that calls `PESUAcademy` logs in through the `live_authenticate` fixture in `tests/conftest.py`, never
  with a `TEST_*` credential it reads itself: a failure inside the service would print the credential in the traceback.
- The unit tests serve PESU Academy's responses from the invented payloads in `tests/conftest.py`, and a live test
  (`tests/functional/test_upstream_shape_functional.py`) checks that they still have the shape of PESU's real responses.
  If it says the payloads no longer match, PESU changed its API: update the payloads to the shape its message names, and
  `app/models/upstream.py` if the service must read a field differently. Copy key names and types only: never put a real
  response, or any value from one, in the payloads.

How to run the tests, the live tests and the benchmarks, and how to write tests, is in
[docs/testing.md](../docs/testing.md). The hooks, and how to run the checks that only run in CI, are in
[docs/development.md](../docs/development.md#code-quality).

## 🚀 Submitting Changes

### 🔀 Create a Branch

Start by creating a new branch for your work from the latest `dev`:

```bash
git fetch origin
git switch -c your-feature-name origin/dev
```

Replace `your-feature-name` with a descriptive name related to the change (e.g., `fix/token-expiry-bug` or
`docs/update-readme`). Everyone pushes branches to the same repository, so pick a name nobody else is using.

### ✏️ Make and Commit Changes

After making your changes, commit them with a clear, conventional message:

```bash
git add .
git commit -m "fix: resolve token expiry issue"
```

Use [Conventional Commits](https://www.conventionalcommits.org/) to keep commit history consistent:

| Type        | Use for…                                       |
| ----------- | ---------------------------------------------- |
| `feat:`     | New features                                   |
| `fix:`      | Bug fixes                                      |
| `docs:`     | Documentation changes                          |
| `style:`    | Formatting (no code change)                    |
| `refactor:` | Code changes that aren't bug fixes or features |
| `test:`     | Adding or modifying tests                      |
| `chore:`    | Maintenance (build, deps, etc.)                |

### 🔢 Bump the Version

Every pull request raises `version` in `pyproject.toml` by exactly one step from `dev`'s, once for the whole pull
request, and runs `uv lock` so `uv.lock` records the same version. For example, if the version on `dev` is `4.18.0`, the
new version is one of:

| Bump  | Next version | Use for…                                                                                                                                                  |
| ----- | ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| minor | `4.19.0`     | The default, whatever the change                                                                                                                          |
| patch | `4.18.1`     | Anything that was meant to be part of the last minor release but was missed or split out into its own pull request, whether a feature, fix, docs or tests |
| major | `5.0.0`      | A backwards-incompatible API or schema change                                                                                                             |

The *Version check* in CI fails on anything else: an unchanged version, a skipped one such as `4.20.0`, or one that
does not reset the numbers to its right, such as `4.19.1`. Only the automatic updates to the agent skills submodule,
opened by the *Update agent skills* workflow, need no bump, as they change nothing in the image.

**If you forget**, a bot does it on your pull request: it raises a version you have not changed to the next minor, and
updates `uv.lock` and `openapi.json` if they are out of date. It never changes a version you set, unless another pull
request was merged with the same one. Run `git pull` after it commits, before you push again.
[docs/development.md](../docs/development.md#if-you-forget-a-generated-file) says exactly what it does.

### 📤 Push and Open a Pull Request

1. Push your branch to the repository:

   ```bash
   git push -u origin your-feature-name
   ```

1. Open a Pull Request (PR) on GitHub targeting the `dev` branch.

1. In your PR:

   - Use a [Conventional Commit](https://www.conventionalcommits.org/) title, such as `feat: add X` or `fix: handle Y`
     (`feat!:` or `fix!:` for a breaking change), as the pull request template describes
   - Include a summary of your changes
   - Link the issue it closes using `Closes #issue-number`; you must be assigned to it (see
     [Get Assigned to an Issue First](#-get-assigned-to-an-issue-first))
   - Add screenshots, terminal output, or examples if relevant

The maintainers will review your PR, provide feedback, and may request changes. Once approved, your PR will be merged
into the `dev` branch. When CI passes on `dev`, deployment to staging is triggered automatically. After successful
validation, changes will be promoted to production, which is triggered manually by authorized maintainers.

## ❓ Need Help?

If you get stuck or have questions:

1. Check the [README.md](../README.md) for usage, and [`docs/`](../docs) for how the service works and how to develop, test and deploy it.
1. Review [open issues](https://github.com/pesu-dev/auth/issues)
   or [pull requests](https://github.com/pesu-dev/auth/pulls) to see if someone else encountered the same problem.
1. Reach out to the maintainers on PESU Discord.
   - Use the `#pesu-auth` channel for questions related to this repository.
   - Search for existing discussions before posting.
1. Open a new issue if you're facing something new or need clarification.

## 🔐 Security

If you discover a security vulnerability, **please do not open a public issue**.

Instead, report it as described in [SECURITY.md](SECURITY.md). We take all security concerns seriously and will
respond promptly.

This service handles students' PESU passwords on every request, so changes must never log, store or return a password,
the access token PESU Academy issues, or any personal data beyond what the API already returns. A client's IP address
is personal data too: it is used only as a rate-limit key, and never logged, returned or used as a metric label.

Don't add CORS without a maintainer decision; see
[Calling pesu-auth from a web app](../README.md#calling-pesu-auth-from-a-web-app) in the README.

## ✨ Code Style Guide

To keep the codebase clean and maintainable, please follow these conventions:

### ✅ General Guidelines

- Write clean, readable code
- Use meaningful variable and function names
- Avoid large functions; keep logic modular and composable
- Use Python 3.14+ syntax when appropriate (e.g., `match`, `|` union types)
- Keep imports sorted and remove unused ones (handled automatically via `ruff`)
- Annotate everything outside `tests/`. `mypy` checks the annotations in strict mode, and the tests' code without
  them (`uv run --all-groups mypy`, also a pre-commit hook). Fix a type error rather than silencing it; when a
  `# type: ignore` is truly needed, name the error code, as in `# type: ignore[method-assign]`, and say why in a
  comment
- Report a failure by raising a `PESUAcademyError` subclass. Its `code` is what callers branch on, so never rename or
  reuse one. Its `message` is what the caller receives, so keep it to the fixed text the API documents; put the
  specifics, such as the username or what PESU Academy answered, in `detail=`, which only the log sees

### 📝 Docstrings & Comments

- Add docstrings to all public functions, classes, and modules
- Use [Google-style docstrings](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings) (or
  consistent alternatives)
- Write comments when logic is non-obvious and avoid restating the code

Example:

```python
def send_otp(email: str) -> bool:
    """Send a one-time password to the given email address.

    Args:
        email (str): The user's email address.

    Returns:
        bool: True if the OTP was sent, False otherwise.
    """
```

## 🏷️ GitHub Labels

We use GitHub labels to categorize and prioritize issues and pull requests. Here’s a guide to help you understand what
each label means:

### 🧭 Frontend or Backend

Every issue has exactly one of these, along with any others that fit:

| Label      | Description                                                         |
| ---------- | ------------------------------------------------------------------- |
| `frontend` | 🎨 The API Explorer page and anything else users see in the browser |
| `backend`  | 🛠️ Everything else: the API, its docs, tests, CI and deployment     |

### 🧑‍💻 Contribution Level

| Label              | Description                                                   |
| ------------------ | ------------------------------------------------------------- |
| `good first issue` | 🟢 Simple, well-scoped tasks good for first-time contributors |
| `help wanted`      | 🟡 Maintainers are actively seeking help on this issue        |

### 🐞 Bug & Error Handling

| Label       | Description                                                 |
| ----------- | ----------------------------------------------------------- |
| `bug`       | 🔴 A defect or unexpected behavior in the application       |
| `invalid`   | 🚫 The issue/PR is not valid or based on a misunderstanding |
| `wontfix`   | ❌ The issue is acknowledged but will not be fixed          |
| `duplicate` | 📑 This issue or PR duplicates an existing one              |

### ✨ Feature Development

| Label         | Description                                             |
| ------------- | ------------------------------------------------------- |
| `enhancement` | 🟢 A request or proposal for improvement or new feature |
| `question`    | ❓ Request for clarification or discussion              |

### 📚 Documentation

| Label           | Description                                          |
| --------------- | ---------------------------------------------------- |
| `documentation` | 📘 Updates to README, docstrings, or inline comments |

### 🧪 Testing & CI/CD

| Label             | Description                                                       |
| ----------------- | ----------------------------------------------------------------- |
| `tests and ci/cd` | 🧪 Changes or issues related to testing or continuous integration |

### 🔒 Authentication & Core

| Label             | Description                                              |
| ----------------- | -------------------------------------------------------- |
| `authentication`  | 🔐 Login, token handling, error flows                    |
| `pesuacademy`     | 🎓 PESUAcademy client, authentication, and profile logic |
| `student profile` | 🧑‍🎓 Profile response parsing & field mapping logic        |

### 🧠 Meta / Organization

| Label | Description                                    |
| ----- | ---------------------------------------------- |
| `api` | ⚙️ Core FastAPI application and route handlers |

> [!NOTE]
> When opening or triaging issues and PRs, feel free to suggest an appropriate label. Maintainers will review
> and apply them accordingly.
>
> Every issue is also tracked on the [PESU Dev Megaboard](https://github.com/orgs/pesu-dev/projects/4), the project
> board for all of PESU Dev. Maintainers add new issues to it, so you don't have to.

## 🧩 Feature Suggestions

If you want to propose a new feature:

1. Check if it already exists in [issues](https://github.com/pesu-dev/auth/issues)
1. Open a new issue using the **"Feature Request"** template if available
1. Clearly explain the use case, proposed solution, and any relevant context

## 📄 License

By contributing to this repository, you agree that your contributions will be licensed under the **MIT License**.
See [`LICENSE`](../LICENSE) for full license text.
