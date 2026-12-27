from __future__ import annotations

import json
from pathlib import Path
from typing import Final

import pytest
from uppercut_skill_lint import FrontMatterError, hidden_settings, read_mapping

from .conftest import Project, entry

CASES: Final[Path] = Path(__file__).resolve().parent / "cases" / "invocability.json"


def cases(kind: str) -> list[str]:
    value: object = json.loads(CASES.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    found: object = value[kind]
    assert isinstance(found, list)
    assert found
    return [str(text) for text in found]


@pytest.mark.parametrize("text", cases("hidden"))
def test_a_setting_that_hides_the_skill_is_found(text: str) -> None:
    assert hidden_settings(read_mapping(text))


@pytest.mark.parametrize("text", cases("visible"))
def test_a_skill_the_model_can_use_passes(text: str) -> None:
    assert hidden_settings(read_mapping(text)) == ()


@pytest.mark.parametrize("text", cases("invalid"))
def test_settings_a_strict_reader_refuses_never_pass(text: str) -> None:
    with pytest.raises(FrontMatterError):
        read_mapping(text)


def test_the_setting_is_named_as_it_is_written() -> None:
    fields: dict[str, object] = read_mapping('disableModelInvocation: 1\npolicy:\n  allow_implicit_invocation: "false"')
    assert hidden_settings(fields) == ("disableModelInvocation: 1", 'policy.allow_implicit_invocation: "false"')


def test_both_places_are_read(project: Project) -> None:
    project.write(
        {
            "alpha/SKILL.md": entry("alpha", "disable-model-invocation: true\n"),
            "beta/SKILL.md": entry("beta", "user-invocable: false\n"),
            "beta/agents/openai.yaml": "policy:\n  allow_implicit_invocation: false\n",
        }
    )
    assert project.lint().findings == [
        "alpha/SKILL.md: hidden-from-model: disable-model-invocation: true keeps the model from using this skill by itself",
        "beta/agents/openai.yaml: hidden-from-model: policy.allow_implicit_invocation: false keeps the model from using this skill by itself",
    ]
