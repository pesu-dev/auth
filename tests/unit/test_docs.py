import re
from typing import get_args

import pytest

from app.cli import build_arg_parser
from app.exceptions.base import ErrorCode


@pytest.fixture
def docs(repository_root):
    return repository_root / "docs"


def test_the_architecture_doc_lists_every_error_with_its_status_and_code(docs, exception_class, make_error):
    """The error table is written by hand, so a new exception class, or a changed status, needs a row."""
    table = (docs / "architecture.md").read_text()
    status = make_error(exception_class).status_code
    row = rf"^\| `{exception_class.__name__}` +\| `{status}` +\| `{exception_class.code}` +\|"
    assert re.search(row, table, flags=re.MULTILINE)


def test_the_architecture_doc_lists_the_codes_without_a_class(docs, classless_error_codes):
    table = (docs / "architecture.md").read_text()
    for code in classless_error_codes:
        assert re.search(rf"^\| .+ \| `{code}` +\|", table, flags=re.MULTILINE), code


def test_the_readme_lists_every_error_code_with_its_status(repository_root, exception_classes, make_error):
    """The README's table is the contract callers branch on, so it has every code and nothing else."""
    section = (repository_root / "README.md").read_text().split("\n### Errors\n", 1)[1].split("\n### ", 1)[0]
    rows = re.findall(r"^\| `([A-Z_]+)` +\| (?:`(\d+)`|any other) +\|", section, flags=re.MULTILINE)

    assert sorted(code for code, _ in rows) == sorted(get_args(ErrorCode))
    documented = dict(rows)
    assert documented["VALIDATION_ERROR"] == "400"
    assert documented["INTERNAL_ERROR"] == "500"
    for error in exception_classes:
        assert documented[error.code] == str(make_error(error).status_code), error.__name__


def test_the_development_doc_lists_every_command_line_option(docs):
    table = (docs / "development.md").read_text()
    options = [option for action in build_arg_parser()._actions for option in action.option_strings]
    for option in options:
        if option not in ("-h", "--help"):
            assert f"| `{option}`" in table, option


def test_the_development_doc_lists_every_environment_variable(docs, repository_root):
    """The application must read nothing from the environment that the configuration table leaves out."""
    table = (docs / "development.md").read_text()
    source = "".join(path.read_text() for path in (repository_root / "app").rglob("*.py"))
    variables = set(re.findall(r"""os\.(?:environ\.get|getenv)\(\s*["'](\w+)["']""", source))
    assert variables, "found no environment variables; the pattern no longer matches how the app reads them"
    for variable in variables:
        assert f"`{variable}`" in table, variable


def test_every_path_the_docs_name_exists(docs, repository_root):
    """The docs point at files and directories by path; a rename must not leave them pointing at nothing."""
    for page in docs.glob("*.md"):
        for path in re.findall(r"`((?:app|tests|scripts|\.github|docs)/[^`<>*{} ]*)`", page.read_text()):
            assert (repository_root / path).exists(), f"{page.name} names {path}, which does not exist"


def test_public_docs_no_longer_link_to_the_grafana_dashboard(repository_root):
    """Monitoring guidance should direct readers to the live metrics endpoints instead."""
    pages = [repository_root / "README.md"]
    for directory in ("docs", ".github"):
        pages.extend((repository_root / directory).rglob("*.md"))
    for page in pages:
        assert "loyalplateau1250.grafana.net" not in page.read_text().lower(), page

    metrics = (repository_root / "docs" / "metrics.md").read_text()
    assert "scraper can tell a restart" in metrics

    deployment = (repository_root / "docs" / "deployment.md").read_text()
    assert "`/metrics`" in deployment
    assert "`?fmt=json`" in deployment
    assert "`METRICS_TOKEN`" in deployment
    assert "[Protecting the endpoint](metrics.md#protecting-the-endpoint)" in deployment
