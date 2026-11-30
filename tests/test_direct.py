import sys
from pathlib import Path
from unittest.mock import ANY, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import direct
import llm
import pytest


def test_build_prompt_includes_question_and_protein_without_retrieval_context():
    prompt = direct.build_prompt("Quel est son rôle ?", "ANXA2")

    assert "Protein: ANXA2" in prompt
    assert "Question: Quel est son rôle ?" in prompt
    assert "no external knowledge or sources have been retrieved" in prompt


def test_direct_forwards_built_prompt_and_selected_model(monkeypatch):
    expected = llm.GenerationResult("custom-model", "Réponse", 1.0, 4, 0.5)
    generate = Mock(return_value=expected)
    monkeypatch.setattr(direct, "generate_answer", generate)

    result = direct.answer_direct("Question", "ANXA2", model="custom-model")

    assert result is expected
    generate.assert_called_once_with(
        direct.build_prompt("Question", "ANXA2"), model="custom-model", language="auto",
        timeout=300,
        max_tokens=1024,
        metrics=ANY,
        stream=False, on_chunk=None,
    )


def test_generate_answer_uses_ollama_with_thinking_disabled(monkeypatch):
    response = Mock()
    response.json.return_value = {
        "model": "qwen3.5:2b", "done": True,
        "response": "Réponse",
        "total_duration": 2_000_000_000,
        "eval_count": 5,
        "eval_duration": 1_000_000_000,
    }
    post = Mock(return_value=response)
    monkeypatch.setattr(llm.requests, "post", post)

    result = llm.generate_answer("Prompt")

    response.raise_for_status.assert_called_once_with()
    assert post.call_args.kwargs["timeout"] == 300
    assert post.call_args.kwargs["json"] == {
        "model": "qwen3.5:2b",
        "prompt": "Answer in the same language as the user's question.\n\nPrompt",
        "stream": False,
        "think": False,
        "options": {"num_predict": 1024},
    }
    assert result.total_duration == 2
    assert result.eval_count == 5
    assert result.eval_duration == 1


def test_language_instruction_can_be_overridden(monkeypatch):
    response = Mock()
    response.json.return_value = {
        "model": "qwen3.5:2b", "response": "Answer", "total_duration": 1, "done": True,
        "eval_count": 1, "eval_duration": 1,
    }
    post = Mock(return_value=response)
    monkeypatch.setattr(llm.requests, "post", post)
    llm.generate_answer("Prompt", language="fr", timeout=600)
    assert post.call_args.kwargs["timeout"] == 600
    assert post.call_args.kwargs["json"]["prompt"].startswith("Answer in French.")


def test_generation_timeout_is_explicit(monkeypatch):
    monkeypatch.setattr(llm.requests, "post", Mock(side_effect=llm.requests.Timeout()))
    with pytest.raises(llm.requests.Timeout, match="Ollama generation timed out.*600"):
        llm.generate_answer("Prompt", timeout=600)


def test_direct_forwards_custom_timeout(monkeypatch):
    generate = Mock()
    monkeypatch.setattr(direct, "generate_answer", generate)
    direct.answer_direct("Question", "ANXA2", timeout=600)
    assert generate.call_args.kwargs["timeout"] == 600


def test_custom_token_limit_and_completion_reason(monkeypatch):
    response = Mock()
    response.json.return_value = {
        "model": "qwen3.5:2b", "response": "Partial answer", "total_duration": 1, "done": True,
        "eval_count": 64, "eval_duration": 1, "done_reason": "length",
    }
    post = Mock(return_value=response)
    monkeypatch.setattr(llm.requests, "post", post)
    result = llm.generate_answer("Prompt", max_tokens=64)
    assert post.call_args.kwargs["json"]["options"]["num_predict"] == 64
    assert post.call_args.kwargs["json"]["think"] is False
    assert result.done_reason == "length"


def test_nonpositive_token_limit_is_rejected():
    with pytest.raises(ValueError, match="max_tokens must be positive"):
        llm.generate_answer("Prompt", max_tokens=0)
