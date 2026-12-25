import json

import pytest

from app.app import app
from scripts.export_openapi import (
    OPENAPI_PATH,
    PLACEHOLDER_VERSION,
    export_openapi,
    main,
    render_schema,
    without_version,
)


@pytest.fixture(autouse=True)
def _fresh_schema():
    """Build the schema anew, and leave no cached one for other tests."""
    app.openapi_schema = None
    yield
    app.openapi_schema = None


@pytest.fixture
def schema_path(tmp_path):
    return tmp_path / "openapi.json"


def test_the_export_is_the_served_schema_without_its_version():
    text = render_schema()

    # The version is in the examples too, and one left anywhere would change the file on every bump
    assert app.version not in text
    exported, served = json.loads(text), app.openapi()
    assert exported["info"]["version"] == PLACEHOLDER_VERSION
    assert exported == json.loads(json.dumps(served).replace(f'"{app.version}"', f'"{PLACEHOLDER_VERSION}"'))


def test_the_version_is_replaced_at_any_depth_in_a_copy():
    schema = {"info": {"version": "1.2.3"}, "examples": [{"version": "1.2.3"}, "1.2.3", "v1.2.3", 1, None]}

    exported = without_version(schema, "1.2.3")

    assert exported == {"info": {"version": "0.0.0"}, "examples": [{"version": "0.0.0"}, "0.0.0", "v1.2.3", 1, None]}
    assert schema["info"] == {"version": "1.2.3"}


def test_exporting_does_not_change_the_served_schema():
    render_schema()

    assert app.openapi()["info"]["version"] == app.version


def test_the_export_does_not_depend_on_the_order_of_the_schema():
    text = render_schema()
    app.openapi_schema = dict(reversed(app.openapi().items()))

    assert render_schema() == text
    assert text.endswith("}\n")


def test_check_passes_once_written(schema_path):
    assert export_openapi(schema_path, check=False) == 0
    assert schema_path.read_text(encoding="utf-8") == render_schema()
    assert export_openapi(schema_path, check=True) == 0


@pytest.mark.parametrize(("content", "problem"), [(None, "is missing"), ("{}\n", "is out of date")])
def test_check_fails_without_writing(schema_path, caplog, content, problem):
    if content is not None:
        schema_path.write_text(content)

    assert export_openapi(schema_path, check=True) == 1

    assert problem in caplog.text
    assert "uv run python scripts/export_openapi.py" in caplog.text
    assert (schema_path.read_text() if schema_path.exists() else None) == content


def test_main_parses_arguments(schema_path):
    args = ["--path", str(schema_path)]

    assert main([*args, "--check"]) == 1
    assert main(args) == 0
    assert main([*args, "--check"]) == 0


def test_the_committed_schema_is_current():
    assert export_openapi(OPENAPI_PATH, check=True) == 0
