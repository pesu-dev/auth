"""Tests for .github/scripts/check_version_bump.py, the CI check that every PR raises the version."""

import pytest


def _pyproject(tmp_path, name, version):
    path = tmp_path / name
    path.write_text(f'[project]\nname = "pesu-auth"\nversion = "{version}"\n')
    return path


def _lock(tmp_path, version):
    path = tmp_path / "uv.lock"
    path.write_text(
        f'version = 1\n\n[[package]]\nname = "pesu-auth"\nversion = "{version}"\nsource = {{ editable = "." }}\n'
    )
    return path


def _run(version_check, monkeypatch, base, head, lock, *extra):
    monkeypatch.setattr(
        "sys.argv",
        ["check", "--base-pyproject", str(base), "--head-pyproject", str(head), "--head-lock", str(lock), *extra],
    )
    return version_check.main()


def _changed(tmp_path, *paths):
    path = tmp_path / "changed_files.txt"
    path.write_text("".join(f"{changed}\n" for changed in paths))
    return path


def _run_change(version_check, tmp_path, monkeypatch, author, paths, head="4.18.0"):
    """Run the check on a change by `author` touching `paths`, from 4.18.0 to `head`."""
    return _run(
        version_check,
        monkeypatch,
        _pyproject(tmp_path, "base.toml", "4.18.0"),
        _pyproject(tmp_path, "head.toml", head),
        _lock(tmp_path, head),
        "--author",
        author,
        "--changed-files",
        str(_changed(tmp_path, *paths)),
    )


def test_reads_the_project_version(version_check, tmp_path):
    assert version_check.read_project_version(_pyproject(tmp_path, "p.toml", "4.18.0")) == "4.18.0"


def test_reads_the_locked_version(version_check, tmp_path):
    assert version_check.read_lock_version(_lock(tmp_path, "5.0.0")) == "5.0.0"


def test_a_lock_without_the_project_has_no_version(version_check, tmp_path):
    path = tmp_path / "uv.lock"
    path.write_text('version = 1\n\n[[package]]\nname = "fastapi"\nversion = "0.141.1"\n')
    assert version_check.read_lock_version(path) is None


def test_the_real_lock_matches_the_real_pyproject(version_check, repository_root):
    locked = version_check.read_lock_version(repository_root / "uv.lock")

    assert locked == version_check.read_project_version(repository_root / "pyproject.toml")


@pytest.mark.parametrize(("version", "parsed"), [("4.18.0", (4, 18, 0)), ("10.0.1", (10, 0, 1)), ("0.0.0", (0, 0, 0))])
def test_parses_major_minor_patch_versions(version_check, version, parsed):
    assert version_check.parse_version(version) == parsed


@pytest.mark.parametrize("version", ["5", "5.0", "5.0.0.1", "5.0.0rc1", "v5.0.0", "5..0", "5.0.x", ""])
def test_anything_but_major_minor_patch_is_refused(version_check, version):
    with pytest.raises(SystemExit, match="not a MAJOR.MINOR.PATCH version"):
        version_check.parse_version(version)


def test_the_next_versions_reset_the_numbers_to_their_right(version_check):
    assert version_check.next_versions((4, 18, 1)) == {"patch": (4, 18, 2), "minor": (4, 19, 0), "major": (5, 0, 0)}


def test_versions_are_written_back_as_dotted_strings(version_check):
    assert version_check.format_version((5, 0, 0)) == "5.0.0"


@pytest.mark.parametrize(
    ("base", "head", "bump"),
    [
        ("4.18.0", "4.18.1", "patch"),
        ("4.18.0", "4.19.0", "minor"),
        ("4.18.0", "5.0.0", "major"),
        ("4.18.3", "4.18.4", "patch"),
        ("4.18.3", "4.19.0", "minor"),
        ("4.18.3", "5.0.0", "major"),
        ("4.9.0", "4.10.0", "minor"),  # numbers, not text: 10 follows 9
        ("0.0.0", "0.0.1", "patch"),
    ],
)
def test_a_one_step_bump_passes(version_check, tmp_path, monkeypatch, capsys, base, head, bump):
    result = _run(
        version_check,
        monkeypatch,
        _pyproject(tmp_path, "base.toml", base),
        _pyproject(tmp_path, "head.toml", head),
        _lock(tmp_path, head),
    )

    assert result == 0
    assert f"Version raised from {base} to {head} (a {bump} bump)" in capsys.readouterr().out


@pytest.mark.parametrize(
    "head",
    [
        "4.18.0",  # unchanged
        "4.17.9",  # lower
        "3.99.99",  # lower major
        "4.18.2",  # two patches
        "4.20.0",  # two minors
        "6.0.0",  # two majors
        "4.19.1",  # a minor that keeps a patch
        "5.0.1",  # a major that keeps a patch
        "5.1.0",  # a major that keeps a minor
        "5.18.0",  # a major that does not reset the minor
    ],
)
def test_anything_but_a_one_step_bump_fails(version_check, tmp_path, monkeypatch, capsys, head):
    base = _pyproject(tmp_path, "base.toml", "4.18.0")
    result = _run(version_check, monkeypatch, base, _pyproject(tmp_path, "head.toml", head), _lock(tmp_path, head))

    output = capsys.readouterr().out
    assert result == 1
    assert f"must go up by exactly one step from 4.18.0, but this PR sets it to {head}" in output
    # It says what the version could be instead
    for allowed in ("4.18.1", "4.19.0", "5.0.0"):
        assert allowed in output


def test_a_version_that_is_not_major_minor_patch_fails(version_check, tmp_path, monkeypatch):
    base = _pyproject(tmp_path, "base.toml", "4.18.0")

    with pytest.raises(SystemExit, match="not a MAJOR.MINOR.PATCH version"):
        _run(version_check, monkeypatch, base, _pyproject(tmp_path, "head.toml", "5.0"), _lock(tmp_path, "5.0"))


def test_a_stale_lock_fails(version_check, tmp_path, monkeypatch, capsys):
    base = _pyproject(tmp_path, "base.toml", "4.18.0")
    head = _pyproject(tmp_path, "head.toml", "5.0.0")

    result = _run(version_check, monkeypatch, base, head, _lock(tmp_path, "4.18.0"))

    assert result == 1
    assert "uv.lock says 4.18.0" in capsys.readouterr().out


def test_reads_the_changed_files_without_blank_lines(version_check, tmp_path):
    path = tmp_path / "changed_files.txt"
    path.write_text(".github/dependabot.yml\n\n  app/app.py  \n")

    assert version_check.read_changed_files(path) == [".github/dependabot.yml", "app/app.py"]


@pytest.mark.parametrize("bot", ["dependabot[bot]", "pesu-dev-gh-app[bot]"])
@pytest.mark.parametrize(
    "changed",
    [
        [".agents/pesudev-skills"],  # a submodule update
        [".github/workflows/ci_checks.yml", ".github/workflows/deploy_prod.yml"],  # a workflow change
        [".agents/pesudev-skills", ".github/agents/implementer.agent.md"],  # with the agents regenerated
    ],
)
def test_a_bot_change_that_deploys_nothing_needs_no_bump(version_check, bot, changed):
    assert version_check.needs_bump(bot, changed) is False


@pytest.mark.parametrize(
    ("author", "changed"),
    [
        ("dependabot[bot]", ["pyproject.toml", "uv.lock"]),  # a uv update
        ("dependabot[bot]", ["Dockerfile"]),  # a base image update
        ("dependabot[bot]", [".github/workflows/ci_checks.yml", "app/app.py"]),  # anything deployed among them
        ("dependabot[bot]", [".agentsx/file"]),  # a prefix, not a folder
        ("dependabot[bot]", []),  # nothing known to have changed
        ("dependabot[bot]", None),  # no list at all
        ("pesu-dev-gh-app[bot]", ["pyproject.toml", "uv.lock"]),  # the app is held to the same paths
        ("pesu-dev-gh-app[bot]", [".agents/pesudev-skills", "app/app.py"]),
        ("pesu-dev-gh-app[bot]", None),
        ("aditeyabaral", [".github/workflows/ci_checks.yml"]),  # a person, whatever they change
        ("dependabot", [".agents/pesudev-skills"]),  # not the bot's login
        ("pesu-dev-gh-app", [".agents/pesudev-skills"]),
        ("copilot-swe-agent[bot]", [".agents/pesudev-skills"]),  # another bot
        (None, [".agents/pesudev-skills"]),  # an author the lookup could not find
        ("", [".agents/pesudev-skills"]),
    ],
)
def test_everything_else_needs_a_bump(version_check, author, changed):
    assert version_check.needs_bump(author, changed) is True


@pytest.mark.parametrize("bot", ["dependabot[bot]", "pesu-dev-gh-app[bot]"])
def test_a_bot_update_that_deploys_nothing_passes_without_a_bump(version_check, tmp_path, monkeypatch, capsys, bot):
    result = _run_change(version_check, tmp_path, monkeypatch, bot, [".agents/pesudev-skills"])

    assert result == 0
    assert f"No bump needed: this update by {bot} touches only .agents/ and .github/" in capsys.readouterr().out


def test_a_dependabot_update_that_deploys_nothing_may_still_bump(version_check, tmp_path, monkeypatch, capsys):
    result = _run_change(version_check, tmp_path, monkeypatch, "dependabot[bot]", [".github/workflows/a.yml"], "4.19.0")

    assert result == 0
    assert "Version raised from 4.18.0 to 4.19.0 (a minor bump)" in capsys.readouterr().out


def test_a_wrong_bump_fails_even_when_none_is_needed(version_check, tmp_path, monkeypatch, capsys):
    result = _run_change(version_check, tmp_path, monkeypatch, "dependabot[bot]", [".github/workflows/a.yml"], "4.20.0")

    assert result == 1
    assert "must go up by exactly one step" in capsys.readouterr().out


def test_an_exempt_update_still_needs_a_lock_in_step(version_check, tmp_path, monkeypatch, capsys):
    result = _run(
        version_check,
        monkeypatch,
        _pyproject(tmp_path, "base.toml", "4.18.0"),
        _pyproject(tmp_path, "head.toml", "4.18.0"),
        _lock(tmp_path, "4.17.0"),
        "--author",
        "dependabot[bot]",
        "--changed-files",
        str(_changed(tmp_path, ".agents/pesudev-skills")),
    )

    assert result == 1
    assert "uv.lock says 4.17.0" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("author", "changed"),
    [
        ("dependabot[bot]", ["pyproject.toml", "uv.lock"]),
        ("aditeyabaral", [".github/workflows/ci_checks.yml"]),
    ],
)
def test_a_change_that_needs_a_bump_fails_without_one(version_check, tmp_path, monkeypatch, capsys, author, changed):
    result = _run_change(version_check, tmp_path, monkeypatch, author, changed)

    assert result == 1
    assert "must go up by exactly one step from 4.18.0, but this PR sets it to 4.18.0" in capsys.readouterr().out
