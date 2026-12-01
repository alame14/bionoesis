"""Lightweight identity and checks for trusted, locally installed E5 snapshots.

Snapshot identity is not a cryptographic integrity attestation. The Hugging Face
cache and installed libraries must be trusted and not modified during a run.
"""

from importlib.metadata import version
import json
import os
from pathlib import Path
import re

EMBEDDING_MODEL = "intfloat/multilingual-e5-small"
MODULE_TYPES = [f"sentence_transformers.models.{name}" for name in ("Transformer", "Pooling", "Normalize")]
POOLING_FLAGS = ("cls_token", "mean_tokens", "max_tokens", "mean_sqrt_len_tokens",
                 "weightedmean_tokens", "lasttoken")
REQUIRED_FILES = ("config.json", "modules.json", "sentence_bert_config.json", "model.safetensors",
                  "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json",
                  "sentencepiece.bpe.model", "1_Pooling/config.json")
OPTIONAL_FILES = ("config_sentence_transformers.json", "2_Normalize/config.json")


def cache_identity(identity):
    """Keep machine paths and transient verification evidence out of cache keys."""
    return {key: identity[key] for key in ("name", "revision", "encoding")}


def _read_json(path):
    if path.stat().st_size > 1_000_000:
        raise ValueError(f"Oversized embedding configuration: {path.name}")
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def inspect_snapshot(snapshot):
    """Validate the supported E5 recipe, without reading weights or tokenizer data."""
    snapshot = Path(snapshot).absolute()
    if (snapshot.parent.name != "snapshots" or snapshot.parent.parent.name !=
            "models--intfloat--multilingual-e5-small" or not re.fullmatch(r"[0-9a-f]{40}", snapshot.name)):
        raise ValueError("Invalid E5 snapshot location or immutable revision")
    # Repository-local and Hub-wide shared blobs are both legitimate targets.
    hub = snapshot.parent.parent.parent.resolve(strict=True)
    signature = []
    for relative in (*REQUIRED_FILES, *OPTIONAL_FILES):
        path = snapshot / relative
        if relative in OPTIONAL_FILES and not os.path.lexists(path):
            signature.append((relative, None))
            continue
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(hub) or not resolved.is_file():
            raise ValueError(f"Embedding component escapes the trusted Hub cache: {relative}")
        stat = resolved.stat()
        if stat.st_size == 0:
            raise ValueError(f"Empty embedding component: {relative}")
        signature.append((relative, str(resolved), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino))
    modules = _read_json(snapshot / "modules.json")
    expected = [{"idx": i, "name": str(i), "path": path, "type": kind}
                for i, (path, kind) in enumerate(zip(("", "1_Pooling", "2_Normalize"), MODULE_TYPES))]
    if modules != expected:
        raise ValueError("Unsupported E5 module structure")
    config = _read_json(snapshot / "config.json")
    sentence = _read_json(snapshot / "sentence_bert_config.json")
    tokenizer = _read_json(snapshot / "tokenizer_config.json")
    pooling = _read_json(snapshot / "1_Pooling/config.json")
    if not all(isinstance(item, dict) for item in (config, sentence, tokenizer, pooling)):
        raise ValueError("Invalid embedding configuration structure")
    dimension = config.get("hidden_size")
    maximum = config.get("max_position_embeddings")
    if (config.get("model_type") != "bert" or config.get("architectures") != ["BertModel"]
            or type(dimension) is not int or dimension <= 0 or type(maximum) is not int or maximum < 512
            or config.get("tokenizer_class") != "XLMRobertaTokenizer"
            or tokenizer.get("tokenizer_class") != "XLMRobertaTokenizer"
            or sentence != {"max_seq_length": 512, "do_lower_case": False}):
        raise ValueError("Unsupported E5 transformer or tokenizer configuration")
    for values in (config, tokenizer):
        if any(key in values for key in ("auto_map", "configuration_files", "tokenizer_file",
                                         "tokenizer_name_or_path", "base_model_name_or_path")):
            raise ValueError("Redirected embedding component is not supported")
    if any((snapshot / name).exists() for name in ("adapter_config.json", "config_sentence_transformers.yaml",
                                                  "processor_config.json", "preprocessor_config.json")):
        raise ValueError("Unsupported embedding adapter or processor configuration")
    expected_pooling = {"word_embedding_dimension": dimension,
                        **{f"pooling_mode_{flag}": flag == "mean_tokens" for flag in POOLING_FLAGS[:4]}}
    if pooling != expected_pooling:
        raise ValueError("Unsupported E5 pooling configuration")
    if (snapshot / OPTIONAL_FILES[0]).exists():
        settings = _read_json(snapshot / OPTIONAL_FILES[0])
        if (not isinstance(settings, dict) or set(settings) - {"__version__", "model_type"}
                or settings.get("model_type", "SentenceTransformer") != "SentenceTransformer"):
            raise ValueError("Unsupported sentence embedding defaults")
    if (snapshot / OPTIONAL_FILES[1]).exists():
        settings = _read_json(snapshot / OPTIONAL_FILES[1])
        if not isinstance(settings, dict) or any(
                key not in ("module_input_name", "module_output_name") or value != "sentence_embedding"
                for key, value in settings.items()):
            raise ValueError("Unsupported normalization configuration")
    return {"_snapshot": str(snapshot), "_signature": signature, "_dimension": dimension,
            "_pooling": pooling}


def embedding_identity():
    """Resolve and validate the installed snapshot without importing an encoder."""
    from huggingface_hub import try_to_load_from_cache

    # Match Sentence Transformers' explicit cache-folder override when present.
    options = {"cache_dir": os.environ["SENTENCE_TRANSFORMERS_HOME"]} if os.environ.get("SENTENCE_TRANSFORMERS_HOME") else {}
    config = try_to_load_from_cache(EMBEDDING_MODEL, "config.json", revision="main", **options)
    identity = {"name": EMBEDDING_MODEL, "revision": None,
                "encoding": {"version": 3, "backend": "torch", "max_seq_length": 512,
                             "normalize_embeddings": True, "convert_to_numpy": True, "dtype": "float32",
                             "prefixes": ["passage: ", "query: "],
                             **{name.replace("-", "_"): version(name) for name in
                                ("sentence-transformers", "transformers", "torch", "tokenizers")}}}
    if isinstance(config, str):
        snapshot = Path(config).parent  # Do not dereference config.json into blobs first.
        identity.update(inspect_snapshot(snapshot))
        identity["revision"] = snapshot.name
    return identity


def verify_loaded_encoder(encoder, identity):
    """Check the controlled local load; missing evidence never permits persistence."""
    current = inspect_snapshot(identity["_snapshot"])
    if current != {key: identity[key] for key in current}:
        raise ValueError("Embedding snapshot changed during loading")
    modules = getattr(encoder, "_modules", None)
    if not isinstance(modules, dict) or len(modules) != 3:
        raise ValueError("Loaded encoder module structure contradicts the local snapshot")
    transformer, pooling, normalize = modules.values()
    for module, name in zip((transformer, pooling, normalize), ("Transformer", "Pooling", "Normalize")):
        if type(module).__name__ != name or not type(module).__module__.startswith("sentence_transformers."):
            raise ValueError("Loaded encoder component contradicts the local snapshot")
    model = getattr(transformer, "auto_model", None)
    config = getattr(model, "config", None)
    tokenizer = getattr(transformer, "tokenizer", None)
    paths = (getattr(config, "_name_or_path", None), getattr(tokenizer, "name_or_path", None))
    for path in paths:
        if path is not None and (not isinstance(path, str) or Path(path).resolve() != Path(identity["_snapshot"]).resolve()):
            raise ValueError("Loaded encoder path contradicts the local snapshot")
    # Older libraries may still expose this corroborating evidence.
    revision = getattr(config, "_commit_hash", None)
    if isinstance(revision, str) and revision and revision != identity["revision"]:
        raise ValueError("Loaded encoder does not match the requested immutable revision")
    if config is None or tokenizer is None or any(path is None for path in paths):
        return False
    if (type(model).__name__ != "BertModel" or not type(model).__module__.startswith("transformers.")
            or type(tokenizer).__name__ not in ("XLMRobertaTokenizer", "XLMRobertaTokenizerFast")
            or not type(tokenizer).__module__.startswith("transformers.")):
        raise ValueError("Loaded transformer or tokenizer class contradicts the local snapshot")
    if (getattr(config, "hidden_size", None) != identity["_dimension"]
            or encoder.max_seq_length != 512 or getattr(transformer, "do_lower_case", None) is not False
            or getattr(transformer, "backend", "torch") != "torch"
            or encoder.get_sentence_embedding_dimension() != identity["_dimension"]):
        raise ValueError("Loaded encoder parameters contradict the local snapshot")
    # ST 6 converts legacy on-disk boolean flags to pooling_mode and renames
    # word_embedding_dimension; older installed versions expose the old fields.
    mode = getattr(pooling, "pooling_mode", None)
    if mode is not None:
        if mode not in ("mean", ("mean",), ["mean"]):
            raise ValueError("Loaded pooling contradicts the local snapshot")
        dimension = getattr(pooling, "embedding_dimension", None)
    else:
        for flag in POOLING_FLAGS:
            if getattr(pooling, f"pooling_mode_{flag}", False) is not (flag == "mean_tokens"):
                raise ValueError("Loaded pooling contradicts the local snapshot")
        dimension = getattr(pooling, "word_embedding_dimension", None)
    if dimension != identity["_dimension"] or getattr(pooling, "include_prompt", True) is not True:
        raise ValueError("Loaded pooling dimension contradicts the local snapshot")
    for name in ("module_input_name", "module_output_name"):
        if getattr(normalize, name, "sentence_embedding") != "sentence_embedding":
            raise ValueError("Loaded normalization contradicts the local snapshot")
    if getattr(encoder, "default_prompt_name", None) is not None or getattr(encoder, "truncate_dim", None) is not None:
        raise ValueError("Loaded encoder defaults contradict the encoding contract")
    return True
