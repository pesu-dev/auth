"""Write the API's OpenAPI schema to openapi.json, so that a change to the API shows in the diff."""

import argparse
import json
import logging
import sys
from pathlib import Path

from app.app import app

OPENAPI_PATH = Path(__file__).resolve().parent.parent / "openapi.json"
FIX_COMMAND = "uv run python scripts/export_openapi.py"
# Every pull request raises the version, so with the real one every pull request would change the file
# and conflict with the others. OpenAPI requires a version, so it cannot be left out.
PLACEHOLDER_VERSION = "0.0.0"


def without_version(value: object, version: str) -> object:
    """Copy part of a schema, with the placeholder wherever the version was.

    The version is in the /health examples as well as in `info`, so every string is compared with it.

    Args:
        value: The schema, or any value inside it. It is not changed.
        version: The version to replace.

    Returns:
        The copy.
    """
    if isinstance(value, dict):
        return {key: without_version(item, version) for key, item in value.items()}
    if isinstance(value, list):
        return [without_version(item, version) for item in value]
    return PLACEHOLDER_VERSION if value == version else value


def render_schema() -> str:
    """Render the schema the API serves as the contents of openapi.json.

    Returns:
        The schema as JSON, with sorted keys so that only a change to the API changes it.
    """
    schema = without_version(app.openapi(), app.version)
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def export_openapi(path: Path, check: bool) -> int:
    """Write the schema to a file, or only report whether the file is current.

    Args:
        path: The file to write or check.
        check: Report a file that is missing or out of date and fail, instead of writing it.

    Returns:
        The exit code: 0 when the file is (now) current, 1 otherwise.
    """
    expected = render_schema()
    if not check:
        path.write_text(expected, encoding="utf-8", newline="\n")
        logging.info(f"Wrote {path}")
        return 0
    if path.exists() and path.read_text(encoding="utf-8") == expected:
        return 0
    logging.error(f"{path} is {'out of date' if path.exists() else 'missing'}. Run: {FIX_COMMAND}")
    return 1


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run the export.

    Args:
        argv: The arguments, without the program name. Defaults to ``sys.argv[1:]``.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if openapi.json is out of date, write nothing")
    parser.add_argument("--path", type=Path, default=OPENAPI_PATH, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    return export_openapi(args.path, args.check)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(main())
