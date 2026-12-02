"""Offline coverage of hybrid orchestration and the shared context budget."""

import sys
from pathlib import Path
from unittest.mock import ANY, Mock

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import hybrid
import llm
import main
import document
from europe_pmc import Document
from retrieval import Passage
from uniprot import Knowledge, Protein


def protein(items=None):
    return Protein("P07355", "Annexin A2", "ANXA2", "Homo sapiens", True,
                   items if items is not None else [Knowledge("FUNCTION", "May support fibrinolysis.",
                       "comments[0]", [{"evidenceCode": "ECO:0000250"}])])


def passages(count=1, title="Study"):
    doc = Document("MED:1", title, "Authors", "2026", "https://example.org", "text", "abstract", "doi")
    return [Passage("evidence " * 50, doc, 0.9 - i / 100) for i in range(count)]


def test_resolution_precedes_document_search_and_one_generation(monkeypatch):
    events = []
    def resolve(identifier, timeout, metrics=None):
        events.append(identifier)
        return protein()
    def retrieve(question, symbol, *args, metrics=None):
        events.append(symbol)
        return passages()
    monkeypatch.setattr(hybrid, "retrieve_protein", resolve)
    monkeypatch.setattr(hybrid, "retrieve_passages", retrieve)
    generate = Mock(return_value=llm.GenerationResult("custom", "Answer", 1, 2, 1))
    monkeypatch.setattr(hybrid, "generate_answer", generate)
    result, context = hybrid.answer_hybrid("Role?", "P07355", model="custom", language="fr",
                                          timeout=90, max_tokens=12)
    assert events == ["P07355", "ANXA2"]
    generate.assert_called_once_with(hybrid.build_prompt("Role?", context), model="custom",
                                     language="fr", timeout=90, max_tokens=12,
                                     context=hybrid.build_context(context), metrics=ANY,
                                     stream=False, on_chunk=None)
    assert result is generate.return_value
    prompt = generate.call_args.args[0]
    assert "[D1] Study" in prompt and "[G1] FUNCTION" in prompt
    assert "ECO:0000250" in prompt and "comments[0]" in prompt
    assert context.passages[0].score == 0.9


@pytest.mark.parametrize("documents,annotations", [(True, False), (False, True), (False, False)])
def test_empty_sources(monkeypatch, caplog, documents, annotations):
    monkeypatch.setattr(hybrid, "retrieve_protein", Mock(return_value=protein(None if annotations else [])))
    monkeypatch.setattr(hybrid, "retrieve_passages", Mock(return_value=passages() if documents else []))
    generate = Mock()
    monkeypatch.setattr(hybrid, "generate_answer", generate)
    hybrid.answer_hybrid("Role?", "ANXA2")
    assert generate.call_count == int(documents or annotations)
    assert ("single knowledge source" in caplog.text) == (documents != annotations)


@pytest.mark.parametrize("error", [ValueError("Unknown protein"), requests.Timeout("offline"),
                                  requests.HTTPError("503")])
def test_resolution_failure_stops_before_documents(monkeypatch, error):
    monkeypatch.setattr(hybrid, "retrieve_protein", Mock(side_effect=error))
    retrieve, generate = Mock(), Mock()
    monkeypatch.setattr(hybrid, "retrieve_passages", retrieve)
    monkeypatch.setattr(hybrid, "generate_answer", generate)
    with pytest.raises(type(error)):
        hybrid.answer_hybrid("Role?", "UNKNOWN")
    retrieve.assert_not_called()
    generate.assert_not_called()


def test_document_failure_does_not_generate_partial_answer(monkeypatch):
    monkeypatch.setattr(hybrid, "retrieve_protein", Mock(return_value=protein()))
    monkeypatch.setattr(hybrid, "retrieve_passages", Mock(side_effect=requests.ConnectionError("offline")))
    generate = Mock()
    monkeypatch.setattr(hybrid, "generate_answer", generate)
    with pytest.raises(requests.ConnectionError):
        hybrid.answer_hybrid("Role?", "ANXA2")
    generate.assert_not_called()


def test_budget_provenance_omissions_and_no_mutation():
    original = protein([Knowledge("FUNCTION", "x" * 800, f"comments[{i}]") for i in range(20)])
    docs = passages(20, "Long title " * 30)
    context = hybrid.select_context("Role?", original, docs, "en")
    assert context.prompt_characters == len(llm.language_instruction("en") + "\n\n" +
                                             hybrid.build_prompt("Role?", context))
    assert context.prompt_characters <= hybrid.MAX_CONTEXT_CHARACTERS
    assert context.passages and context.protein.knowledge
    assert len(context.passages) + context.omitted_passages == len(docs)
    assert len(context.protein.knowledge) + context.protein.omitted_count == 20
    assert len(original.knowledge) == 20 and original.omitted_count == 0
    assert all(len(item.value) == 800 for item in context.protein.knowledge)


def test_unused_budget_reallocated_and_oversized_items_omitted():
    original = protein([Knowledge("FUNCTION", "x" * 10000, "huge")])
    docs = passages(20)
    context = hybrid.select_context("Role?", original, docs)
    assert sum(len(p.text) for p in context.passages) > 2500
    assert context.protein.knowledge == [] and context.protein.omitted_count == 1
    assert [p.score for p in context.passages] == sorted([p.score for p in context.passages], reverse=True)


def test_fixed_prompt_exact_budget_and_long_question(monkeypatch):
    context = hybrid.select_context("Role?", protein([]), [])
    monkeypatch.setattr(hybrid, "MAX_CONTEXT_CHARACTERS", context.prompt_characters)
    assert hybrid.select_context("Role?", protein([]), []).prompt_characters == context.prompt_characters
    with pytest.raises(ValueError, match="exceed the context budget"):
        hybrid.select_context("Role? extra", protein([]), [])


def test_hybrid_cli_labels_single_source_and_metrics(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "hybrid", "--protein", "P07355",
                                     "--question", "Role?"])
    monkeypatch.setattr(main.requests, "get", Mock(return_value=Mock(json=Mock(return_value={
        "models": [{"name": llm.DEFAULT_MODEL}]}))))
    context = hybrid.select_context("Role?", protein(), passages())
    monkeypatch.setattr(hybrid, "answer_hybrid", Mock(return_value=(
        llm.GenerationResult("model", "Answer", 1, 2, 1, "length"), context)))
    main.main()
    output = capsys.readouterr()
    assert "[D1] Study" in output.out and "[G1] FUNCTION" in output.out
    assert "Pipeline duration" in output.out and "Ollama total duration" in output.out
    assert "token limit" in output.err


def test_document_wrapper_reuses_retrieval_and_forwards_options(monkeypatch):
    selected = passages()
    retrieve = Mock(return_value=selected)
    generate = Mock()
    monkeypatch.setattr(document, "retrieve_passages", retrieve)
    monkeypatch.setattr(document, "generate_answer", generate)
    result, retained = document.answer_document("Role?", "ANXA2", model="custom", limit=3,
        abstracts_only=True, top_k=2, language="en", timeout=90, max_tokens=12, document_timeout=15)
    retrieve.assert_called_once_with("Role?", "ANXA2", 3, True, 2, 15, metrics=ANY)
    generate.assert_called_once_with(document.build_prompt("Role?", "ANXA2", selected),
        model="custom", language="en", timeout=90, max_tokens=12,
        context=document.build_context(selected), metrics=ANY, stream=False, on_chunk=None)
    assert retained is selected and result is generate.return_value


def test_retrieve_passages_delegates_encoder_loading_until_cache_lookup(monkeypatch):
    docs = passages()[0].document
    monkeypatch.setattr(document, "retrieve_documents", Mock(return_value=[docs]))
    encoder = Mock()
    factory = Mock(return_value=encoder)
    monkeypatch.setitem(sys.modules, "sentence_transformers", Mock(SentenceTransformer=factory))
    search = Mock(return_value=passages())
    monkeypatch.setattr(document, "semantic_search", search)
    selected = document.retrieve_passages("Role?", "ANXA2", top_k=2)
    assert selected is search.return_value
    factory.assert_not_called()
    assert search.call_args.args[0] == "ANXA2: Role?"
    assert search.call_args.args[2:] == (None, 2)
    assert search.call_args.kwargs["cache"] is None


def test_hybrid_context_can_be_prepared_without_generation(monkeypatch):
    resolved = protein()
    monkeypatch.setattr(hybrid, "retrieve_protein", Mock(return_value=resolved))
    monkeypatch.setattr(hybrid, "retrieve_passages", Mock(return_value=passages()))
    generation = Mock(side_effect=AssertionError("generation forbidden"))
    monkeypatch.setattr(hybrid, "generate_answer", generation)
    context = hybrid.retrieve_hybrid_context("Role?", "ANXA2")
    assert context.protein.accession == resolved.accession
    assert context.passages and context.embeddings_used
    generation.assert_not_called()


@pytest.mark.parametrize("mode", ["direct", "document", "graph", "hybrid"])
def test_cli_pipeline_duration_for_every_mode(monkeypatch, capsys, mode):
    import direct
    import graph

    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", mode, "--protein", "ANXA2",
                                     "--question", "Role?"])
    monkeypatch.setattr(main.requests, "get", Mock(return_value=Mock(json=Mock(return_value={
        "models": [{"name": llm.DEFAULT_MODEL}]}))))
    answer = llm.GenerationResult("model", "Answer", 1, 2, 1)
    import application
    monkeypatch.setattr(application, "answer_direct", Mock(return_value=answer))
    monkeypatch.setattr(document, "answer_document", Mock(return_value=(answer, [])))
    monkeypatch.setattr(graph, "answer_graph", Mock(return_value=(answer, protein())))
    context = hybrid.select_context("Role?", protein(), [])
    monkeypatch.setattr(hybrid, "answer_hybrid", Mock(return_value=(answer, context)))
    clock = [10.0]
    def measured_answer(*args, **kwargs):
        clock[0] += 2.5
        return answer
    monkeypatch.setattr(application, "answer_direct", measured_answer)
    monkeypatch.setattr(document, "answer_document", lambda *a, **kw: (measured_answer(), []))
    monkeypatch.setattr(graph, "answer_graph", lambda *a, **kw: (measured_answer(), protein()))
    monkeypatch.setattr(hybrid, "answer_hybrid", lambda *a, **kw: (measured_answer(), context))
    original_get = main.requests.get
    def preflight_get(*args, **kwargs):
        clock[0] += 4.0
        return original_get(*args, **kwargs)
    monkeypatch.setattr(main.requests, "get", preflight_get)
    monkeypatch.setattr(application.time, "perf_counter", lambda: clock[0])
    main.main()
    output = capsys.readouterr().out
    assert "Pipeline duration: 2.50 s" in output
    assert "Ollama preflight HTTP check: 4.000000 s (outside pipeline)" in output


def test_generation_failure_propagates_without_retry(monkeypatch):
    monkeypatch.setattr(hybrid, "retrieve_protein", Mock(return_value=protein()))
    monkeypatch.setattr(hybrid, "retrieve_passages", Mock(return_value=passages()))
    generate = Mock(side_effect=requests.Timeout("Ollama timeout"))
    monkeypatch.setattr(hybrid, "generate_answer", generate)
    with pytest.raises(requests.Timeout):
        hybrid.answer_hybrid("Role?", "ANXA2")
    assert generate.call_count == 1


def test_all_evidence_oversized_skips_generation(monkeypatch):
    resolved = protein([Knowledge("FUNCTION", "x" * 10000, "field")])
    selected = passages(title="x" * 10000)
    monkeypatch.setattr(hybrid, "retrieve_protein", Mock(return_value=resolved))
    monkeypatch.setattr(hybrid, "retrieve_passages", Mock(return_value=selected))
    generate = Mock()
    monkeypatch.setattr(hybrid, "generate_answer", generate)
    result, context = hybrid.answer_hybrid("Role?", "ANXA2")
    assert result is None and context.omitted_passages == 1
    assert context.protein.omitted_count == 1
    generate.assert_not_called()


def test_hybrid_forwards_retrieval_settings(monkeypatch):
    resolve = Mock(return_value=protein())
    retrieve = Mock(return_value=[])
    monkeypatch.setattr(hybrid, "retrieve_protein", resolve)
    monkeypatch.setattr(hybrid, "retrieve_passages", retrieve)
    monkeypatch.setattr(hybrid, "generate_answer", Mock())
    hybrid.answer_hybrid("Role?", "P07355", limit=3, top_k=2, abstracts_only=True,
                         document_timeout=15, uniprot_timeout=12)
    resolve.assert_called_once_with("P07355", timeout=12, metrics=ANY)
    retrieve.assert_called_once_with("Role?", "ANXA2", 3, True, 2, 15, metrics=ANY)
