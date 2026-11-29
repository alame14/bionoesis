"""Offline tests for UniProt resolution, provenance and graph mode."""

import sys
from pathlib import Path
from unittest.mock import ANY, Mock

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import graph
import llm
import main
import uniprot


def entry(accession="P07355", taxon=9606):
    return {
        "primaryAccession": accession, "entryType": "UniProtKB reviewed (Swiss-Prot)",
        "organism": {"taxonId": taxon, "scientificName": "Homo sapiens"},
        "proteinDescription": {"recommendedName": {"fullName": {"value": "Annexin A2"}}},
        "genes": [{"geneName": {"value": "ANXA2"}}],
        "comments": [{"commentType": "FUNCTION", "texts": [{
            "value": "May support fibrinolysis (By similarity).",
            "evidences": [{"evidenceCode": "ECO:0000250", "source": "UniProtKB", "id": "P07356"}],
        }]}, {"commentType": "SUBCELLULAR LOCATION", "subcellularLocations": [
            {"location": {"value": "Cell membrane", "evidences": [{"evidenceCode": "ECO:0000269"}]}}
        ]}, {"commentType": "DISEASE", "disease": {
            "diseaseId": "Example disease", "description": "Example annotation"},
            "texts": [{"value": "Association, not proof of causation."}]}],
        "uniProtKBCrossReferences": [{"database": "Reactome", "id": "R-HSA-75205",
            "properties": [{"key": "PathwayName", "value": "Dissolution of Fibrin Clot"}]}],
    }


def response(data, **kwargs):
    return Mock(json=Mock(return_value=data), **kwargs)


def test_exact_human_reviewed_resolution(monkeypatch):
    get = Mock(return_value=response({"results": [entry()]}))
    monkeypatch.setattr(uniprot.requests, "get", get)
    protein = uniprot.retrieve_protein("anxa2", timeout=12)
    assert protein.accession == "P07355"
    assert protein.reviewed
    assert get.call_args.kwargs["params"]["query"] == "gene_exact:ANXA2 AND organism_id:9606 AND reviewed:true"
    assert get.call_args.kwargs["timeout"] == 12


def test_accession_and_nonhuman_rejection(monkeypatch):
    get = Mock(return_value=response(entry()))
    monkeypatch.setattr(uniprot.requests, "get", get)
    assert uniprot.retrieve_protein("P07355").gene == "ANXA2"
    assert get.call_args.args[0].endswith("/P07355.json")
    get.return_value = response(entry(taxon=10090))
    with pytest.raises(ValueError, match="not a human"):
        uniprot.retrieve_protein("P07355")


def test_unreviewed_fallback(monkeypatch):
    data = entry()
    data["entryType"] = "UniProtKB unreviewed (TrEMBL)"
    get = Mock(side_effect=[response({"results": []}), response({"results": [data]})])
    monkeypatch.setattr(uniprot.requests, "get", get)
    assert not uniprot.retrieve_protein("ANXA2").reviewed
    assert "reviewed:true" not in get.call_args.kwargs["params"]["query"]


def test_ambiguity_is_not_silently_resolved(monkeypatch):
    monkeypatch.setattr(uniprot.requests, "get", Mock(return_value=response({"results": [entry(), entry("P12345")]})))
    with pytest.raises(ValueError, match="Ambiguous.*P07355.*P12345"):
        uniprot.retrieve_protein("ANXA2")


def test_missing_protein_and_accession(monkeypatch):
    monkeypatch.setattr(uniprot.requests, "get", Mock(return_value=response({"results": []})))
    with pytest.raises(ValueError, match="No human"):
        uniprot.retrieve_protein("UNKNOWN")
    monkeypatch.setattr(uniprot.requests, "get", Mock(return_value=response({}, status_code=404)))
    with pytest.raises(ValueError, match="No UniProt entry"):
        uniprot.retrieve_protein("P07355")


@pytest.mark.parametrize("error", [requests.Timeout("timeout"), requests.ConnectionError("offline"), requests.HTTPError("503")])
def test_network_errors_propagate_after_bounded_retry(monkeypatch, error):
    get = Mock(side_effect=error)
    monkeypatch.setattr(uniprot.requests, "get", get)
    import source_client
    sleep = Mock()
    monkeypatch.setattr(source_client.time, "sleep", sleep)
    with pytest.raises(requests.RequestException):
        uniprot.retrieve_protein("ANXA2")
    assert get.call_count == (1 if isinstance(error, requests.HTTPError) else 3)
    assert sleep.call_count == (0 if isinstance(error, requests.HTTPError) else 2)


def test_http_status_checked(monkeypatch):
    reply = response({})
    reply.raise_for_status.side_effect = requests.HTTPError("503")
    monkeypatch.setattr(uniprot.requests, "get", Mock(return_value=reply))
    with pytest.raises(requests.HTTPError):
        uniprot.retrieve_protein("ANXA2")


def test_provenance_qualifiers_and_missing_categories():
    protein = uniprot.parse_entry(entry())
    assert protein.knowledge[0].field == "comments[0].texts[0]"
    assert protein.knowledge[0].evidence[0]["id"] == "P07356"
    prompt = graph.build_prompt("Role?", protein)
    assert "[1] FUNCTION: May support fibrinolysis (By similarity)." in prompt
    assert "ECO:0000250" in prompt
    assert protein.url in prompt
    assert "PATHWAY, GO" in prompt
    assert "do not prove biological absence" in prompt
    assert "R-HSA-75205" in prompt


def test_graph_forwards_generation_options(monkeypatch):
    protein = uniprot.parse_entry(entry())
    retrieve = Mock(return_value=protein)
    generate = Mock(return_value=llm.GenerationResult("model", "Answer", 1, 2, 1))
    monkeypatch.setattr(graph, "retrieve_protein", retrieve)
    monkeypatch.setattr(graph, "generate_answer", generate)
    result, resolved = graph.answer_graph("Role?", "ANXA2", model="model", language="fr",
        timeout=90, max_tokens=50, uniprot_timeout=12)
    assert resolved.accession == protein.accession
    assert result is generate.return_value
    retrieve.assert_called_once_with("ANXA2", timeout=12, metrics=ANY)
    generate.assert_called_once_with(graph.build_prompt("Role?", resolved), model="model",
        language="fr", timeout=90, max_tokens=50, context=graph.build_context(resolved), metrics=ANY,
        stream=False, on_chunk=None)


def test_no_annotations_or_resolution_failure_skips_generation(monkeypatch):
    data = entry()
    data.pop("comments")
    data.pop("uniProtKBCrossReferences")
    protein = uniprot.parse_entry(data)
    retrieve = Mock(return_value=protein)
    generate = Mock()
    monkeypatch.setattr(graph, "retrieve_protein", retrieve)
    monkeypatch.setattr(graph, "generate_answer", generate)
    assert graph.answer_graph("Role?", "ANXA2") == (None, protein)
    retrieve.side_effect = ValueError("Ambiguous")
    with pytest.raises(ValueError):
        graph.answer_graph("Role?", "ANXA2")
    generate.assert_not_called()


def test_invalid_inputs_do_not_request(monkeypatch):
    get = Mock()
    monkeypatch.setattr(uniprot.requests, "get", get)
    for identifier in ("", "ANXA2 OR *", "ANXA2/other"):
        with pytest.raises(ValueError):
            uniprot.retrieve_protein(identifier)
    with pytest.raises(ValueError):
        uniprot.retrieve_protein("ANXA2", timeout=0)
    get.assert_not_called()


def test_context_is_bounded_and_omissions_are_explicit():
    protein = uniprot.parse_entry(entry())
    protein.knowledge.extend([uniprot.Knowledge("FUNCTION", "x" * 1000, "comments[9]") for _ in range(20)])
    selected = graph.select_context("Role?", protein)
    assert len(graph.build_prompt("Role?", selected)) <= graph.MAX_CONTEXT_CHARACTERS
    assert selected.omitted_count > 0
    assert any(item.category == "Reactome" for item in selected.knowledge)
    assert len(protein.knowledge) == 25


def test_oversized_annotation_is_not_silently_truncated():
    protein = uniprot.parse_entry(entry())
    protein.knowledge = [uniprot.Knowledge("FUNCTION", "x" * 10000, "comments[0]")]
    selected = graph.select_context("Role?", protein)
    assert selected.knowledge == []
    assert selected.omitted_count == 1


def test_location_qualifiers_remain_grouped():
    data = entry()
    data["comments"][1]["subcellularLocations"][0]["topology"] = {"value": "Peripheral membrane protein"}
    protein = uniprot.parse_entry(data)
    locations = [item for item in protein.knowledge if item.category == "SUBCELLULAR LOCATION"]
    assert len(locations) == 1
    assert "Cell membrane; topology: Peripheral membrane protein" in locations[0].value
    assert locations[0].evidence == [{"evidenceCode": "ECO:0000269"}]


def test_cli_rejects_nonpositive_uniprot_timeout(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "graph", "--protein", "ANXA2",
        "--question", "Role?", "--uniprot-timeout", "0"])
    get = Mock()
    monkeypatch.setattr(main.requests, "get", get)
    with pytest.raises(SystemExit, match="2"):
        main.main()
    get.assert_not_called()


def test_graph_cli_displays_sources_and_metrics(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "graph", "--protein", "ANXA2",
        "--question", "Role?", "--uniprot-timeout", "12"])
    monkeypatch.setattr(main.requests, "get", Mock(return_value=response({"models": [{"name": llm.DEFAULT_MODEL}]})))
    answer = Mock(return_value=(llm.GenerationResult(llm.DEFAULT_MODEL, "Grounded answer", 1, 2, 1), uniprot.parse_entry(entry())))
    monkeypatch.setattr(graph, "answer_graph", answer)
    main.main()
    output = capsys.readouterr().out
    assert "P07355" in output and "comments[0].texts[0]" in output
    assert "Grounded answer" in output and "Generation metrics" in output
    assert answer.call_args.kwargs["uniprot_timeout"] == 12


def test_graph_cli_resolution_failure_exits(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "graph", "--protein", "ANXA2", "--question", "Role?"])
    monkeypatch.setattr(main.requests, "get", Mock(return_value=response({"models": [{"name": llm.DEFAULT_MODEL}]})))
    monkeypatch.setattr(graph, "answer_graph", Mock(side_effect=ValueError("Ambiguous protein")))
    with pytest.raises(SystemExit, match="1"):
        main.main()
    assert "Execution failed (type=ValueError)" in capsys.readouterr().err
