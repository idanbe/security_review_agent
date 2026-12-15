"""
Strict Model - the base for everything pydantic validates here: tool arguments and the report

Strict means no guessing: unknown fields are refused and nothing is converted, so "1", 2.0 and
true are not line numbers. The same class both validates the data and generates the JSON schema
(model_json_schema()), so what the LLM is told and what the code enforces can't drift apart.

Run: uv run strict_model.py
"""

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

LineNumber = Annotated[int, Field(ge=1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def validation_errors(model: type[BaseModel], data: Any) -> list[str]:
    """Readable problems, one per string ("start_line: Input should be a valid integer"); empty when valid."""
    try:
        model.model_validate(data)
    except ValidationError as error:
        return [f'{"/".join(str(part) for part in problem["loc"]) or model.__name__}: {problem["msg"]}'
                for problem in error.errors()]
    return []


if __name__ == "__main__":
    class Demo(StrictModel):
        start_line: LineNumber

    print("valid   ->", validation_errors(Demo, {"start_line": 1}))
    print("invalid ->", validation_errors(Demo, {"start_line": "1", "extra": True}))
