"""End-to-end offline CLI tests retaining real prompt construction and HTTP payloads."""

import hashlib
import json
import sys
from types import SimpleNamespace
from uuid import UUID
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import direct
import document
import graph
import hybrid
import llm
import main
from europe_pmc import Document
from retrieval import Passage
from uniprot import Knowledge, Protein


@pytest.fixture
def evidence():
    protein = Protein("P07355", "Annexin A2", "ANXA2", "Homo sapiens", True,
                      [Knowledge("FUNCTION", "May support fibrinolysis.", "comments[0]",
                                 [{"evidenceCode": "ECO:0000250"}])])
    doc = Document("MED:1", "Study", "Authors", "2026", "https://example.org",
                   "Full text not exported", "abstract", "doi")
    return protein, [Passage("Selected evidence.", doc, 0.9123456789)]


def setup_run(monkeypatch, evidence):
    protein, passages = evidence
    monkeypatch.setattr(graph, "retrieve_protein", Mock(return_value=protein))
    monkeypatch.setattr(hybrid, "retrieve_protein", Mock(return_value=protein))
    monkeypatch.setattr(document, "retrieve_passages", Mock(return_value=passages))
    monkeypatch.setattr(hybrid, "retrieve_passages", Mock(return_value=passages))
    monkeypatch.setattr(main.requests, "get", Mock(return_value=Mock(json=Mock(return_value={
        "models": [{"name": llm.DEFAULT_MODEL}]}))))
    post = Mock(return_value=Mock(json=Mock(return_value={
        "model": "reported-model", "response": "Answer", "total_duration": 2_000_000_000,
        "eval_count": 4, "eval_duration": 500_000_000, "done_reason": "length"})))
    monkeypatch.setattr(llm.requests, "post", post)
    return post


# SHA-256 snapshots computed from the unmodified HEAD prompt builders.
BASELINE = {
    "direct": "d664eb68db5fde382d6a7a234a427f5d9f449046f910837c040e894646c72044",
    "document": "4d38066bb71a1626a8bdfe61e55eb8ef0ab965bdfdaf31c2d49016f66d3ab0e1",
    "graph": "696f57c3037df03a7e95f2017aa37200047ed71a8c4966335a02b850b31d5612",
    "hybrid": "01f9ffe1fa2262dd073ed9c067ada23bafb1674e414c5eb12b01da5707b56868",
}


@pytest.mark.parametrize("mode", BASELINE)
@pytest.mark.parametrize("show,export", [(False, False), (True, False), (False, True), (True, True)])
def test_modes_and_options(monkeypatch, capsys, tmp_path, evidence, mode, show, export):
    post = setup_run(monkeypatch, evidence)
    path = tmp_path / "experiment.json"
    argv = ["main.py", "--mode", mode, "--protein", "ANXA2", "--question", "Role?"]
    if show:
        argv += ["--show-context"]
    if export:
        argv += ["--export", str(path)]
    monkeypatch.setattr(sys, "argv", argv)
    main.main()
    output = capsys.readouterr()
    assert ("Context inspection" in output.out) == show
    assert "Answer" in output.out and "Generation metrics" in output.out
    assert "token limit" in output.err
    payload = post.call_args.kwargs["json"]
    prefix = llm.language_instruction("auto") + "\n\n"
    assert payload["prompt"].startswith(prefix)
    assert hashlib.sha256(payload["prompt"][len(prefix):].encode()).hexdigest() == BASELINE[mode]
    assert payload == {"model": llm.DEFAULT_MODEL, "prompt": payload["prompt"],
                       "stream": False, "think": False, "options": {"num_predict": 1024}}
    assert post.call_args.kwargs["timeout"] == 300
    assert post.call_count == 1
    assert path.exists() == export
    if not export:
        return
    data = json.loads(path.read_text())
    assert data["prompt"] == payload["prompt"]
    assert data["status"] == "completed" and data["schema_version"] == "1.1"
    assert datetime.fromisoformat(data["timestamp"]).utcoffset().total_seconds() == 0
    assert data["models"]["generation"]["reported"] == "reported-model"
    assert data["metrics"]["generation"]["tokens_per_second"] == 8
    if mode == "direct":
        assert data["context"] is None and data["references"] == []
        assert data["models"]["embeddings"] is None
    else:
        assert data["context"] in data["prompt"]
        if show:
            assert data["context"] in output.out
        refs = {ref["id"]: ref for ref in data["references"]}
        for source in ("documentary", "structured"):
            for item in data["retrieval"][source]:
                assert f"[{item['reference_id']}]" in data["context"]
                assert item["reference_id"] in refs
        for item in data["retrieval"]["documentary"]:
            assert item["score"] == 0.9123456789
            assert refs[item["reference_id"]]["doi"] == "doi"
        for item in data["retrieval"]["structured"]:
            assert item["evidence"] == evidence[0].knowledge[0].evidence
            assert "score" not in item
    assert "Full text not exported" not in path.read_text()


@pytest.mark.parametrize("mode", ["document", "graph", "hybrid"])
def test_no_evidence_export(monkeypatch, tmp_path, capsys, mode):
    protein = Protein("P07355", "Annexin A2", "ANXA2", "Homo sapiens", True, [])
    post = setup_run(monkeypatch, (protein, []))
    path = tmp_path / "empty.json"
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", mode, "--protein", "ANXA2",
                                      "--question", "Role?", "--show-context", "--export", str(path)])
    main.main()
    data = json.loads(path.read_text())
    assert data["status"] == "no_evidence"
    assert data["prompt"] is data["context"] is data["answer"] is None
    assert data["metrics"]["generation"] is None
    post.assert_not_called()
    assert "No context used" in capsys.readouterr().out


def test_hybrid_embeddings_used_when_all_passages_omitted(monkeypatch, tmp_path, evidence):
    protein, passages = evidence
    passages[0].text = "x" * 10000
    post = setup_run(monkeypatch, (protein, passages))
    path = tmp_path / "hybrid.json"
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "hybrid", "--protein", "ANXA2",
                                      "--question", "Role?", "--export", str(path)])
    main.main()
    data = json.loads(path.read_text())
    assert data["models"]["embeddings"]["used"] is True
    assert data["retrieval"]["documentary"] == []
    assert data["retrieval"]["omissions"]["documentary"] == 1
    assert len(data["references"]) == 1
    assert data["prompt"] == post.call_args.kwargs["json"]["prompt"]


def test_generation_error_does_not_export(monkeypatch, tmp_path, evidence):
    post = setup_run(monkeypatch, evidence)
    post.side_effect = llm.requests.Timeout("offline")
    path = tmp_path / "failed.json"
    monkeypatch.setattr(sys, "argv", ["main.py", "--protein", "ANXA2", "--question", "Role?",
                                      "--export", str(path)])
    with pytest.raises(SystemExit, match="1"):
        main.main()
    assert not path.exists()


def test_shared_publication_keeps_distinct_citations(monkeypatch, tmp_path, evidence):
    protein, passages = evidence
    passages.append(Passage("Second passage.", passages[0].document, 0.8))
    post = setup_run(monkeypatch, (protein, passages))
    path = tmp_path / "document.json"
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "document", "--protein", "ANXA2",
        "--question", "Role?", "--language", "fr", "--timeout", "90", "--max-tokens", "50",
        "--export", str(path)])
    main.main()
    data = json.loads(path.read_text())
    assert [ref["id"] for ref in data["references"]] == ["1", "2"]
    assert data["references"][0]["identifier"] == data["references"][1]["identifier"]
    assert "[1] Study\nSelected evidence." in data["context"]
    assert "[2] Study\nSecond passage." in data["context"]
    assert data["prompt"].startswith("Answer in French.\n\n")
    assert data["prompt"] == post.call_args.kwargs["json"]["prompt"]
    assert post.call_args.kwargs["timeout"] == 90
    assert data["configuration"]["generation"]["num_predict"] == 50


def test_omitted_annotations_not_exported(monkeypatch, tmp_path, evidence):
    protein, passages = evidence
    protein.knowledge.append(Knowledge("FUNCTION", "x" * 10000, "oversized"))
    setup_run(monkeypatch, (protein, passages))
    path = tmp_path / "graph.json"
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "graph", "--protein", "ANXA2",
        "--question", "Role?", "--export", str(path)])
    main.main()
    data = json.loads(path.read_text())
    assert data["retrieval"]["omissions"]["structured"] == 1
    assert len(data["retrieval"]["structured"]) == len(data["references"]) == 1
    assert "oversized" not in path.read_text()


def test_cli_export_failure_preserves_answer(monkeypatch, tmp_path, evidence, capsys):
    setup_run(monkeypatch, evidence)
    path = tmp_path / "existing.json"
    path.write_text("original")
    monkeypatch.setattr(sys, "argv", ["main.py", "--protein", "ANXA2", "--question", "Role?",
                                      "--export", str(path)])
    with pytest.raises(SystemExit, match="1"):
        main.main()
    output = capsys.readouterr()
    assert "Answer" in output.out and "Cannot export" in output.err
    assert path.read_text() == "original"


def setup_complete_pipeline(monkeypatch, empty=False, oversized_document=False):
    """Retain source parsing, selection and generation; fake only network/encoder."""
    entry = {"primaryAccession": "P07355", "organism": {"taxonId": 9606, "scientificName": "Homo sapiens"},
             "genes": [{"geneName": {"value": "ANXA2"}}],
             "entryType": "UniProtKB reviewed (Swiss-Prot)",
             "comments": [] if empty else [{"commentType": "FUNCTION", "texts": [{"value": "Evidence"}]}]}
    def get(url, **kwargs):
        if url.endswith("/tags"):
            data = {"models": [{"name": llm.DEFAULT_MODEL}]}
        elif "uniprot" in url:
            data = {"results": [entry]}
        else:
            data = {"resultList": {"result": [] if empty else [
                {"id": "1", "title": "x" * 10000 if oversized_document else "Study", "abstractText": "Evidence"}]}}
        return Mock(status_code=200, json=Mock(return_value=data))
    monkeypatch.setattr(main.requests, "get", get)
    post = Mock(return_value=Mock(status_code=200, json=Mock(return_value={
        "model": llm.DEFAULT_MODEL, "response": "Answer", "total_duration": 2_000_000_000,
        "load_duration": 100_000_000, "prompt_eval_duration": 200_000_000,
        "prompt_eval_count": 30, "eval_count": 4, "eval_duration": 500_000_000})))
    monkeypatch.setattr(llm.requests, "post", post)
    encoder = Mock()
    encoder.encode.side_effect = [np.array([[1., 0.]]), np.array([1., 0.])]
    factory = Mock(return_value=encoder)
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=factory))
    return post, factory


@pytest.mark.parametrize("mode", BASELINE)
@pytest.mark.parametrize("level", ["DEBUG", "INFO", "ERROR"])
def test_full_pipeline_observability(monkeypatch, tmp_path, capsys, mode, level):
    post, encoder_factory = setup_complete_pipeline(monkeypatch)
    path = tmp_path / "run.json"
    log = tmp_path / "run.log"
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", mode, "--protein", "ANXA2",
        "--question", "Private biological question", "--abstracts-only", "--export", str(path),
        "--log-file", str(log), "--log-level", level])
    main.main()
    data = json.loads(path.read_text())
    output = capsys.readouterr()
    text = log.read_text()
    assert UUID(data["experiment_id"]).version == 4
    assert data["experiment_id"] in output.out
    assert "Answer" in output.out and "Generation metrics" in output.out
    assert "maximum observed" in output.out
    if level != "ERROR":
        assert data["experiment_id"] in text and "request_started" in text
    else:
        assert not text
    if level != "DEBUG":
        assert "Private biological question" not in text
    durations = data["metrics"]["stage_durations_seconds"]
    assert durations["generation_call"] is not None
    assert durations["context_and_prompt_building"] is not None
    assert data["metrics"]["prompt_characters"] == len(data["prompt"])
    assert data["metrics"]["context_characters"] == (len(data["context"]) if data["context"] is not None else None)
    assert data["metrics"]["generation"]["prompt_eval_count"] == 30
    assert data["metrics"]["generation"]["load_duration_seconds"] == 0.1
    assert data["metrics"]["memory"]["python_rss_max_observed_bytes"] == 1000
    assert data["metrics"]["memory"]["samples"][0]["point"] == "pipeline_start"
    assert data["metrics"]["memory"]["samples"][-1]["point"] == "pipeline_end"
    assert data["external_requests"][0]["operation"] == "model_check"
    assert data["external_requests"][-1]["operation"] == "generation"
    stats = data["retrieval"]["statistics"]
    if mode in ("document", "hybrid"):
        encoder_factory.assert_called_once()
        assert stats["documentary"]["passages_vectorized"] == 1
        assert stats["documentary"]["passages_semantically_selected"] == 1
        assert durations["document_retrieval"] is not None
        assert durations["passage_embeddings"] is not None
        search = next(trace for trace in data["external_requests"] if trace["source"] == "Europe PMC")
        assert "Private biological question" in search["parameters"]["query"]
        assert ("Private biological question" in text) == (level == "DEBUG")
    else:
        encoder_factory.assert_not_called()
        assert stats["documentary"] is None and durations["document_retrieval"] is None
    if mode in ("graph", "hybrid"):
        assert stats["structured"]["annotations_retrieved"] == 1
        assert durations["protein_resolution"] is not None
        assert durations["structured_parsing"] is not None
        assert durations["context_selection"] is not None
    else:
        assert stats["structured"] is None and durations["protein_resolution"] is None
    assert data["prompt"] == post.call_args.kwargs["json"]["prompt"]
    assert post.call_count == 1


@pytest.mark.parametrize("mode", ["document", "graph", "hybrid"])
def test_full_pipeline_no_evidence_metrics(monkeypatch, tmp_path, mode):
    post, factory = setup_complete_pipeline(monkeypatch, empty=True)
    path = tmp_path / "empty.json"
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", mode, "--protein", "ANXA2", "--question", "Role?",
                                      "--export", str(path)])
    main.main()
    data = json.loads(path.read_text())
    assert data["status"] == "no_evidence"
    assert data["metrics"]["generation"] is None
    assert data["metrics"]["prompt_characters"] is data["metrics"]["context_characters"] is None
    assert data["metrics"]["stage_durations_seconds"]["generation_call"] is None
    assert data["metrics"]["memory"]["samples"]
    if mode != "graph":
        assert data["retrieval"]["statistics"]["documentary"]["passages_vectorized"] == 0
    post.assert_not_called()
    factory.assert_not_called()


def test_hybrid_vectorized_passage_can_be_omitted(monkeypatch, tmp_path):
    post, factory = setup_complete_pipeline(monkeypatch, oversized_document=True)
    path = tmp_path / "hybrid.json"
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "hybrid", "--protein", "ANXA2", "--question", "Role?",
                                      "--abstracts-only", "--export", str(path)])
    main.main()
    data = json.loads(path.read_text())
    assert data["models"]["embeddings"]["used"] is True
    assert data["retrieval"]["statistics"]["documentary"]["passages_vectorized"] == 1
    assert data["retrieval"]["documentary"] == []
    assert data["retrieval"]["omissions"]["documentary"] == 1
    assert data["metrics"]["hybrid_prompt_characters"] == data["metrics"]["prompt_characters"]
    factory.assert_called_once()
    post.assert_called_once()


@pytest.mark.parametrize("level", ["DEBUG", "ERROR"])
def test_logging_only_does_not_create_export_representation(monkeypatch, tmp_path, capsys, level):
    setup_complete_pipeline(monkeypatch)
    import experiment
    builder = Mock(side_effect=AssertionError("Export should remain independent"))
    monkeypatch.setattr(experiment, "build_experiment", builder)
    log = tmp_path / "only.log"
    monkeypatch.setattr(sys, "argv", ["main.py", "--protein", "ANXA2", "--question", "Role?",
                                      "--log-file", str(log), "--log-level", level])
    main.main()
    builder.assert_not_called()
    assert log.exists()
    assert "Answer" in capsys.readouterr().out


@pytest.mark.parametrize("failure", ["xml", "embeddings", "ollama_payload"])
def test_component_errors_are_logged_without_partial_exports(monkeypatch, tmp_path, failure):
    post, factory = setup_complete_pipeline(monkeypatch)
    if failure == "xml":
        original_get = main.requests.get
        def bad_xml(url, **kwargs):
            reply = original_get(url, **kwargs)
            if "europepmc" in url:
                reply.json.return_value = {"resultList": {"result": [{"abstractText": "<invalid>"}]}}
            return reply
        monkeypatch.setattr(main.requests, "get", bad_xml)
    elif failure == "embeddings":
        factory.side_effect = RuntimeError("Authorization: Bearer secret")
    else:
        post.return_value.json.return_value = {"model": llm.DEFAULT_MODEL}
    path = tmp_path / "failure.json"
    log = tmp_path / "failure.log"
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "document", "--protein", "ANXA2", "--question", "Role?",
                                      "--abstracts-only", "--export", str(path), "--log-file", str(log)])
    with pytest.raises(SystemExit, match="1"):
        main.main()
    text = log.read_text()
    assert "Execution failed" in text and "pipeline_finished" in text
    assert "outcome=error_or_interruption" in text
    assert "secret" not in text and not path.exists()


def test_missing_ollama_metrics_export_as_null(monkeypatch, tmp_path, capsys):
    post, _ = setup_complete_pipeline(monkeypatch)
    post.return_value.json.return_value = {"model": llm.DEFAULT_MODEL, "response": "Answer"}
    path = tmp_path / "no_server_metrics.json"
    monkeypatch.setattr(sys, "argv", ["main.py", "--protein", "ANXA2", "--question", "Role?", "--export", str(path)])
    main.main()
    data = json.loads(path.read_text())
    assert all(value is None for value in data["metrics"]["generation"].values())
    assert data["metrics"]["stage_durations_seconds"]["generation_call"] is not None
    assert "Generation speed: unavailable" in capsys.readouterr().out
