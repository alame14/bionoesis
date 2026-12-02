"""Inspection and portable JSON export of completed experiments."""

import json
import os
from pathlib import Path


def build_experiment(options, result, passages, protein, hybrid, duration, timestamp,
                     metrics=None, experiment_id=None):
    """Serialize only selected evidence and values retained during execution."""
    references = []
    documentary = []
    structured = []
    for index, passage in enumerate(passages, 1):
        reference_id = f"D{index}" if options.mode == "hybrid" else str(index)
        doc = passage.document
        references.append({"id": reference_id, "source": "Europe PMC",
                           **{key: getattr(doc, key) for key in
                               ("identifier", "title", "authors", "year", "url", "content_type", "doi")}})
        references[-1].update(provenance=doc.provenance, identifiers=doc.identifiers,
                              source_records=doc.source_records, content_selection=doc.content_selection)
        documentary.append({"reference_id": reference_id, "text": passage.text,
                            "score": passage.score})
    if protein is not None:
        for index, item in enumerate(protein.knowledge, 1):
            reference_id = f"G{index}" if options.mode == "hybrid" else str(index)
            references.append({"id": reference_id, "source": "UniProt", "url": protein.url,
                               "field": item.field, "provenance": protein.provenance})
            structured.append({"reference_id": reference_id, "category": item.category,
                               "value": item.value, "field": item.field, "evidence": item.evidence})
    documentary_mode = options.mode in ("document", "hybrid")
    structured_mode = options.mode in ("graph", "hybrid")
    embeddings = None
    if documentary_mode:
        from retrieval import EMBEDDING_MODEL

        embeddings = {"name": EMBEDDING_MODEL,
                      "used": hybrid.embeddings_used if hybrid is not None else bool(passages),
                      "revision": (metrics.embedding_identity or {}).get("revision") if metrics else None,
                      "encoding": (metrics.embedding_identity or {}).get("encoding") if metrics else None,
                      "loaded": metrics.embedding_loaded if metrics else None,
                      "provenance": metrics.embedding_provenance if metrics else None}
    generation_metrics = None if result is None else {
        "total_duration_seconds": result.total_duration,
        "eval_count": result.eval_count, "eval_duration_seconds": result.eval_duration,
        "tokens_per_second": result.tokens_per_second,
        "load_duration_seconds": result.load_duration,
        "prompt_eval_count": result.prompt_eval_count,
        "prompt_eval_duration_seconds": result.prompt_eval_duration,
        "done_reason": result.done_reason,
        "time_to_first_token_seconds": result.time_to_first_token_seconds,
    }
    from llm import OLLAMA_URL

    configuration = {
        "generation": {"language": options.language, "timeout_seconds": options.timeout,
                       "endpoint": getattr(options, "endpoint", OLLAMA_URL),
                       "stream": getattr(options, "stream", False), "think": False,
                       "num_predict": options.max_tokens},
        "documentary": ({"timeout_seconds": options.document_timeout, "limit": options.limit,
                          "top_k": options.top_k, "abstracts_only": options.abstracts_only,
                         "chunk_size_characters": 500} if documentary_mode else None),
        "structured": ({"timeout_seconds": options.uniprot_timeout} if structured_mode else None),
    }
    from cache import CacheConfig
    from source_client import retry_configuration

    configuration["cache"] = getattr(options, "cache_config", CacheConfig(enabled=False)).export()
    configuration["source_requests"] = retry_configuration() if documentary_mode or structured_mode else None
    if structured_mode:
        if options.mode == "hybrid":
            from hybrid import MAX_CONTEXT_CHARACTERS
        else:
            from graph import MAX_CONTEXT_CHARACTERS
        configuration["prompt_budget_characters"] = MAX_CONTEXT_CHARACTERS
        configuration["budget_includes_language_instruction"] = options.mode == "hybrid"
    return {
        "schema_version": "1.3", "timestamp": timestamp, "experiment_id": experiment_id,
        "status": "completed" if result is not None else "no_evidence",
        "question": options.question, "mode": options.mode,
        "protein": {"input": options.protein, "resolved": None if protein is None else {
            **{key: getattr(protein, key) for key in
               ("accession", "name", "gene", "organism", "reviewed")}, "url": protein.url}},
        "configuration": configuration,
        "models": {"generation": {"requested": options.model,
                                  "reported": result.model if result is not None else None},
                   "embeddings": embeddings},
        "retrieval": {"structured": structured, "documentary": documentary,
                      "operations": metrics.retrieval_operations if metrics else [],
                      "deduplication": metrics.deduplication if metrics else None,
                      "statistics": metrics.statistics if metrics is not None else None,
                      "omissions": {"structured": protein.omitted_count if protein else None,
                                    "documentary": hybrid.omitted_passages if hybrid else None}},
        "context": result.context if result is not None else None,
        "prompt": result.prompt if result is not None else None,
        "answer": result.answer if result is not None else None,
        "references": references,
        "metrics": {"pipeline_duration_seconds": duration, "generation": generation_metrics,
                     "cache": metrics.cache_summary() if metrics else None,
                     "retry_wait_duration_seconds": metrics.retry_wait_duration if metrics else None,
                     "time_to_first_response_seconds": metrics.time_to_first_response_seconds if metrics is not None else None,
                    "preflight_duration_seconds": metrics.preflight_duration if metrics is not None else None,
                    "stage_durations_seconds": metrics.stage_durations if metrics is not None else None,
                    "memory": metrics.memory_summary() if metrics is not None else None,
                    "context_characters": (len(result.context) if result is not None and result.context is not None else None),
                    "prompt_characters": len(result.prompt) if result is not None and result.prompt is not None else None,
                     "hybrid_prompt_characters": hybrid.prompt_characters if hybrid else None},
        "external_requests": metrics.external_requests if metrics is not None else [],
        "cache": {"operations": metrics.cache_operations if metrics else [],
                   "enabled_for_run": (getattr(options, "cache_config", CacheConfig(enabled=False)).enabled
                                       and options.mode != "direct" and not any(
                                          event["kind"] == "cache_unavailable" for event in metrics.degradations)) if metrics else None,
                  "storage_failed": any(e["kind"] == "cache_unavailable" for e in metrics.degradations) if metrics else False},
        "degradation": {"active": bool(metrics.degradations) if metrics else False,
                        "events": metrics.degradations if metrics else []},
    }


def show_context(experiment):
    """Display evidence metadata and the exact retained context."""
    print("\n--- Context inspection ---")
    if experiment["mode"] == "direct":
        print("No external knowledge: direct mode.")
        return
    references = {item["id"]: item for item in experiment["references"]}
    for source in ("structured", "documentary"):
        for item in experiment["retrieval"][source]:
            reference = references[item["reference_id"]]
            print(f"[{item['reference_id']}] {json.dumps(reference, ensure_ascii=False)}")
            print(item.get("text", item.get("value")))
            if source == "documentary":
                print(f"Similarity score: {item['score']}")
            else:
                print(f"{item['category']} | {item['field']}")
                print(f"Evidence: {json.dumps(item['evidence'], ensure_ascii=False)}")
                print("Similarity score: not applicable (structured selection).")
    print("\n--- Final context used for generation ---")
    print(experiment["context"] if experiment["context"] is not None
          else "No context used: no answer generated.")


def validate_export_destination(path):
    """Reject obvious destination problems without reserving or touching a file."""
    destination = Path(path)
    try:
        destination.lstat()
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError("Export destination already exists")
    if not destination.parent.is_dir():
        raise NotADirectoryError("Export parent must be an existing directory")


def export_experiment(path, experiment):
    """Create an export exclusively; remove our file if writing fails."""
    # Serialize before creating a file, including strict rejection of NaN/Infinity.
    content = (json.dumps(experiment, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    destination = Path(path)
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
    except BaseException:
        destination.unlink()
        raise
