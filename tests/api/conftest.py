"""Real API/application/engine integration with synthetic network and E5 boundaries."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
import requests
from fastapi.testclient import TestClient

from api.app import create_app
from embedding_helpers import configure_encoder
from execution import RunControl
from llm import DEFAULT_MODEL
from settings import ServerSettings


@pytest.fixture
def pipeline(monkeypatch):
    import retrieval
    import source_client

    identity = retrieval.embedding_identity()
    identity["encoding"].update(backend="torch", max_seq_length=512, normalize_embeddings=True,
        convert_to_numpy=True, dtype="float32", prefixes=["passage: ", "query: "],
        sentence_transformers="synthetic", transformers="synthetic", torch="synthetic", tokenizers="synthetic")
    encoder = configure_encoder(Mock(), identity)
    encoder.encode.side_effect = lambda text, **kwargs: (
        np.array([1., 0.], dtype=np.float32) if isinstance(text, str)
        else np.tile(np.array([1., 0.], dtype=np.float32), (len(text), 1)))
    factory = Mock(return_value=encoder)
    import sys
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=factory))
    monkeypatch.setattr(source_client.time, "sleep", Mock())
    monkeypatch.setattr(RunControl, "wait", lambda control, seconds: control.checkpoint())
    state = SimpleNamespace(
        entry={"primaryAccession": "P07355", "organism": {"taxonId": 9606, "scientificName": "Homo sapiens"},
               "genes": [{"geneName": {"value": "ANXA2"}}], "entryType": "UniProtKB reviewed (Swiss-Prot)",
               "comments": [{"commentType": "FUNCTION", "texts": [{"value": "May support fibrinolysis.",
                             "evidences": [{"evidenceCode": "ECO:0000250"}]}]}]},
        records=[{"id": "1", "source": "MED", "title": "Synthetic study", "abstractText": "Selected evidence.",
                  "authorString": "Authors", "pubYear": "2026", "doi": "10.1234/example", "pmcid": "PMC1"}],
        models=[{"name": DEFAULT_MODEL}], entries=None,
        get_calls=[], post_calls=[], responses=[], factory=factory,
        failures={}, statuses={}, full_xml=b"<article><body><p>Full text evidence.</p></body></article>",
        generation={"model": DEFAULT_MODEL, "response": " Exact é🧬\n ", "done": True,
                    "total_duration": 2_000_000_000, "load_duration": 100_000_000,
                    "prompt_eval_duration": 200_000_000, "prompt_eval_count": 30,
                    "eval_duration": 500_000_000, "eval_count": 4, "done_reason": "stop"},
    )

    def response(source, data=None, content=None):
        status = state.statuses.get(source, 200)
        reply = Mock(status_code=status, headers={}, content=content)
        reply.json.return_value = data
        if status >= 400:
            reply.raise_for_status.side_effect = requests.HTTPError("private upstream detail", response=reply)
        state.responses.append(reply)
        return reply

    def get(url, **kwargs):
        source = "Ollama" if url.endswith("/tags") else "UniProt" if "uniprot" in url else "Europe PMC"
        state.get_calls.append((source, url, kwargs))
        if source in state.failures:
            raise state.failures[source]
        if source == "Ollama":
            return response(source, {"models": state.models})
        if source == "UniProt":
            data = {"results": state.entries if state.entries is not None else [state.entry]} if url.endswith("/search") else state.entry
            return response(source, data)
        if url.endswith("fullTextXML"):
            return response(source, content=state.full_xml)
        return response(source, {"resultList": {"result": state.records}})

    def post(url, **kwargs):
        state.post_calls.append((url, kwargs))
        if "generation" in state.failures:
            raise state.failures["generation"]
        reply = response("generation", state.generation)
        reply.iter_lines.side_effect = lambda **kwargs: iter([json.dumps(state.generation).encode("utf-8")])
        return reply

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", post)
    return state


@pytest.fixture
def client(pipeline):
    with TestClient(create_app(ServerSettings())) as client:
        yield client
