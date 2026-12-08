"""Use the same synthetic result and boundary cases as the browser decoder."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from api.schemas import QueryResult

FIXTURES = Path(__file__).resolve().parents[2] / "frontend/tests/fixtures"


@pytest.mark.parametrize("case", json.loads((FIXTURES / "contract-cases.json").read_text()))
def test_shared_result_contract(case):
    data = json.loads((FIXTURES / "direct.json").read_text())
    target = data
    for key in case["path"][:-1]:
        target = target[key]
    target[case["path"][-1]] = case["value"]
    if not case["valid"]:
        with pytest.raises(ValidationError):
            QueryResult.model_validate(data)
        return
    data["configuration"]["generation"]["endpoint"] = "private"
    public = QueryResult.model_validate(data).model_dump(exclude_unset=True)
    assert "endpoint" not in public["configuration"]["generation"]
    del data["configuration"]["generation"]["endpoint"]
    assert public == data
