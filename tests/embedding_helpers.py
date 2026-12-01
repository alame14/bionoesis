"""Synthetic local snapshots and encoder metadata; never import real models."""

import json
from pathlib import Path
from types import SimpleNamespace

from embedding_model import EMBEDDING_MODEL, MODULE_TYPES, POOLING_FLAGS, inspect_snapshot

REVISION = "a" * 40


def snapshot_identity(root, revision=REVISION, dimension=2):
    snapshot = Path(root) / "models--intfloat--multilingual-e5-small" / "snapshots" / revision
    snapshot.mkdir(parents=True, exist_ok=True)
    configs = {
        "modules.json": [{"idx": i, "name": str(i), "path": path, "type": kind}
                         for i, (path, kind) in enumerate(zip(("", "1_Pooling", "2_Normalize"), MODULE_TYPES))],
        "config.json": {"architectures": ["BertModel"], "model_type": "bert", "hidden_size": dimension,
                        "max_position_embeddings": 512, "tokenizer_class": "XLMRobertaTokenizer"},
        "sentence_bert_config.json": {"max_seq_length": 512, "do_lower_case": False},
        "tokenizer_config.json": {"tokenizer_class": "XLMRobertaTokenizer"},
        "special_tokens_map.json": {},
        "1_Pooling/config.json": {"word_embedding_dimension": dimension,
                                  **{f"pooling_mode_{flag}": flag == "mean_tokens" for flag in POOLING_FLAGS[:4]}},
    }
    for relative, value in configs.items():
        path = snapshot / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
    for relative in ("model.safetensors", "tokenizer.json", "sentencepiece.bpe.model"):
        (snapshot / relative).write_bytes(b"synthetic-not-a-model")
    return {"name": EMBEDDING_MODEL, "revision": revision, "encoding": {"version": 3},
            **inspect_snapshot(snapshot)}


def configure_encoder(encoder, identity):
    def component(name, **values):
        cls = type(name, (SimpleNamespace,), {"__module__": "sentence_transformers.synthetic"})
        return cls(**values)
    config = SimpleNamespace(_name_or_path=identity["_snapshot"], hidden_size=identity["_dimension"], _commit_hash=None)
    bert = type("BertModel", (SimpleNamespace,), {"__module__": "transformers.synthetic"})
    tokenizer = type("XLMRobertaTokenizer", (SimpleNamespace,), {"__module__": "transformers.synthetic"})
    transformer = component("Transformer", auto_model=bert(config=config),
                            tokenizer=tokenizer(name_or_path=identity["_snapshot"]),
                            do_lower_case=False, backend="torch")
    pooling = component("Pooling", pooling_mode="mean", embedding_dimension=identity["_dimension"], include_prompt=True)
    encoder._modules = {"0": transformer, "1": pooling, "2": component("Normalize")}
    encoder._first_module.return_value = transformer
    encoder.max_seq_length = 512
    encoder.default_prompt_name = None
    encoder.truncate_dim = None
    # Vector-dimension rejection tests deliberately return a different encode size.
    encoder.get_sentence_embedding_dimension.return_value = identity["_dimension"]
    return encoder
