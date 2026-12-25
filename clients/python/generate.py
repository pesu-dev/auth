"""Generate the client's types from the service's openapi.json."""

import json
import re
from pathlib import Path
from typing import Any

from datamodel_code_generator import DataModelType, InputFileType, LiteralType, PythonVersion, generate
from datamodel_code_generator.format import Formatter

CLIENT = Path(__file__).resolve().parent
OPENAPI_PATH = CLIENT.parent.parent / "openapi.json"
MODELS_PATH = CLIENT / "src" / "pesu_auth_client" / "_models.py"

# The schemas the client returns, with the name and docstring each gets here. The rest are for operators, or are sent
# or raised by the client itself.
MODELS = {
    "ProfileModel": (
        "Profile",
        "A student's profile.\n\nA field is None when PESU Academy has no value for it, or when it was not requested.",
    ),
    "ResponseModel": ("Login", "A successful login."),
    "HealthModel": ("Health", "The state of the service."),
}


def snake_case(name: str) -> str:
    """Write one of the API's camelCase names as a Python attribute name.

    Args:
        name: The name in the API, such as `campusCode`.

    Returns:
        The attribute's name, such as `campus_code`.
    """
    return re.sub(r"(?=[A-Z])", "_", name).lower()


def select_models(openapi: dict[str, Any]) -> dict[str, Any]:
    """Cut the service's schema down to what the client returns, under the client's names.

    Args:
        openapi: The service's OpenAPI schema. It is not changed.

    Returns:
        An OpenAPI schema with the client's models, and the names of the profile fields.
    """
    schemas = openapi["components"]["schemas"]
    selected = {name: schemas[api_name] | {"description": doc} for api_name, (name, doc) in MODELS.items()}
    selected["ProfileField"] = {
        "description": "The name of a field of `Profile`.",
        "enum": [snake_case(name) for name in schemas["ProfileModel"]["properties"]],
        "type": "string",
    }
    text = json.dumps({"openapi": openapi["openapi"], "info": openapi["info"], "components": {"schemas": selected}})
    for api_name, (name, _) in MODELS.items():
        text = text.replace(f'"#/components/schemas/{api_name}"', f'"#/components/schemas/{name}"')
    result: dict[str, Any] = json.loads(text)
    return result | {"paths": {}}


def write_models(path: Path) -> None:
    """Generate the client's types.

    Args:
        path: The file to write them to.
    """
    generate(
        json.dumps(select_models(json.loads(OPENAPI_PATH.read_text(encoding="utf-8")))),
        input_filename="openapi.json",
        input_file_type=InputFileType.OpenAPI,
        output=path,
        output_model_type=DataModelType.DataclassesDataclass,
        target_python_version=PythonVersion.PY_311,
        frozen_dataclasses=True,
        keyword_only=True,
        snake_case_field=True,
        # Types only: a value this version of the client does not know yet must not make it fail
        enum_field_as_literal=LiteralType.All,
        use_schema_description=True,
        use_field_description=True,
        disable_timestamp=True,
        formatters=[Formatter.BUILTIN],
    )


if __name__ == "__main__":
    write_models(MODELS_PATH)
    print(f"Wrote {MODELS_PATH}")
