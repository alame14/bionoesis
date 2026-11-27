"""End-to-end offline CLI tests retaining real prompt construction and HTTP payloads."""

import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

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
    assert data["status"] == "completed" and data["schema_version"] == "1.0"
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
