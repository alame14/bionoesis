import sys
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import direct
import llm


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
    generate.assert_called_once_with(direct.build_prompt("Question", "ANXA2"), model="custom-model")


def test_generate_answer_uses_ollama_with_thinking_disabled(monkeypatch):
    response = Mock()
    response.json.return_value = {
        "model": "qwen3.5:2b",
        "response": "Réponse",
        "total_duration": 2_000_000_000,
        "eval_count": 5,
        "eval_duration": 1_000_000_000,
    }
    post = Mock(return_value=response)
    monkeypatch.setattr(llm.requests, "post", post)

    result = llm.generate_answer("Prompt")

    response.raise_for_status.assert_called_once_with()
    assert post.call_args.kwargs["json"] == {
        "model": "qwen3.5:2b",
        "prompt": "Prompt",
        "stream": False,
        "think": False,
    }
    assert result.total_duration == 2
    assert result.eval_count == 5
    assert result.eval_duration == 1
