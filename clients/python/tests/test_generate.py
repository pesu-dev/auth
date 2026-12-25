import generate


def test_the_types_are_generated_from_the_current_schema(tmp_path):
    """The other tests are about the types on disk, which may be from before a change to openapi.json."""
    generate.write_models(tmp_path / "_models.py")

    current = (tmp_path / "_models.py").read_text()
    assert generate.MODELS_PATH.read_text() == current, "Run `uv run python generate.py`"
