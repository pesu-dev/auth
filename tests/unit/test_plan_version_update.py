"""Tests for .github/scripts/plan_version_update.py, which decides what CI does about a pull request's version."""

import plan_version_update
import pytest


@pytest.mark.parametrize(
    ("fork", "head", "dev", "expected"),
    [
        pytest.param("5.34.0", "5.34.0", "5.34.0", {"action": "bump", "version": "5.35.0"}, id="not-changed"),
        pytest.param("5.34.2", "5.34.2", "5.34.2", {"action": "bump", "version": "5.35.0"}, id="after-a-patch"),
        pytest.param("5.34.0", "5.34.0", "5.35.0", {"action": "merge"}, id="not-changed-and-dev-moved"),
        pytest.param("5.34.0", "5.35.0", "5.35.0", {"action": "merge"}, id="taken-by-another-pull-request"),
        pytest.param("5.34.0", "5.35.0", "5.34.0", {"action": "keep"}, id="already-minor"),
        pytest.param("5.34.0", "5.34.1", "5.34.0", {"action": "keep"}, id="patch-by-hand"),
        pytest.param("5.34.0", "6.0.0", "5.34.0", {"action": "keep"}, id="major-by-hand"),
        pytest.param("5.34.0", "6.0.0", "5.35.0", {"action": "keep"}, id="major-by-hand-and-dev-moved"),
        pytest.param("5.34.0", "5.40.0", "5.34.0", {"action": "keep"}, id="wrong-by-hand-is-for-the-version-check"),
    ],
)
def test_the_plan(tmp_path, monkeypatch, capsys, fork, head, dev, expected):
    arguments = ["plan"]
    for name, version in (("fork", fork), ("head", head), ("dev", dev)):
        path = tmp_path / f"{name}.toml"
        path.write_text(f'[project]\nname = "pesu-auth"\nversion = "{version}"\n')
        arguments += [f"--{name}-pyproject", str(path)]
    monkeypatch.setattr("sys.argv", arguments)

    assert plan_version_update.main() == 0
    assert dict(line.split("=") for line in capsys.readouterr().out.splitlines()) == expected
