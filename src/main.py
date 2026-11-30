"""Command-line entry point for BioNoesis retrieval modes."""

import argparse
import logging
import math
import sys
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests

from direct import answer_direct
from llm import DEFAULT_MODEL, OLLAMA_URL
from instrumentation import RunMetrics, utc_timestamp
from logging_config import LoggingFailure, close_logging, configure_logging
from cache import CacheConfig, LocalCache

logger = logging.getLogger("bionoesis.main")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ask a protein question with local generation.")
    parser.add_argument("--question", help="Question about the protein")
    parser.add_argument("--protein", help="Explicit protein identifier, e.g. ANXA2")
    cache_options = parser.add_mutually_exclusive_group()
    cache_options.add_argument("--no-cache", action="store_true", help="Disable all cache reads and writes")
    cache_options.add_argument("--refresh-cache", action="store_true", help="Recompute and replace validated cache entries")
    cache_options.add_argument("--clear-cache", action="store_true", help="Delete BioNoesis cache entries only, then exit")
    parser.add_argument("--cache-dir", type=Path, help="Directory containing the application SQLite cache")
    parser.add_argument("--cache-ttl-days", type=float, default=7, help="External data validity in days (default: 7)")
    parser.add_argument("--allow-stale-cache", action="store_true", help="Allow compatible expired data after temporary source failure")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model to use")
    parser.add_argument("--timeout", type=float, default=300,
                        help="Ollama generation timeout in seconds (default: 300)")
    parser.add_argument("--max-tokens", type=int, default=1024,
                        help="Maximum generated tokens (default: 1024)")
    parser.add_argument("--stream", action="store_true", help="Display generation fragments progressively")
    parser.add_argument("--document-timeout", type=float, default=60,
                        help="Europe PMC request timeout in seconds (default: 60)")
    parser.add_argument("--uniprot-timeout", type=float, default=60,
                        help="UniProt request timeout in seconds (default: 60)")
    parser.add_argument("--mode", choices=("direct", "document", "graph", "hybrid"), default="direct")
    parser.add_argument("--language", choices=("auto", "fr", "en"), default="auto",
                        help="Answer language (default: same language as question)")
    parser.add_argument("--limit", type=int, default=10, help="Maximum Europe PMC records (default: 10)")
    parser.add_argument("--top-k", type=int, default=5, help="Maximum context passages (default: 5)")
    parser.add_argument("--abstracts-only", action="store_true", help="Use abstracts only instead of available full texts")
    parser.add_argument("--show-context", action="store_true", help="Inspect selected evidence and the exact context")
    parser.add_argument("--export", metavar="PATH", help="Export a completed experiment to a new JSON file")
    parser.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO",
                        help="Technical logging threshold (default: INFO)")
    parser.add_argument("--log-file", metavar="PATH", help="Also write technical logs to a new UTF-8 file")
    args = parser.parse_args()
    if not math.isfinite(args.cache_ttl_days * 86400) or args.cache_ttl_days <= 0:
        parser.error("--cache-ttl-days must be finite and positive")
    if args.allow_stale_cache and (args.no_cache or args.refresh_cache or args.clear_cache):
        parser.error("--allow-stale-cache cannot be combined with --no-cache, --refresh-cache or --clear-cache")
    if args.clear_cache:
        allowed = {"--clear-cache", "--cache-dir", "--log-level", "--log-file"}
        if any(token.split("=", 1)[0] not in allowed for token in sys.argv[1:] if token.startswith("--")):
            parser.error("--clear-cache is a standalone maintenance operation")
    elif args.question is None or args.protein is None:
        parser.error("--question and --protein are required")
    args.cache_config = CacheConfig(args.cache_dir, not args.no_cache, args.refresh_cache,
                                    args.cache_ttl_days * 86400, args.allow_stale_cache)
    database = args.cache_config.path / "cache.sqlite3"
    for output in (args.export, args.log_file):
        if output and Path(output).resolve() == database.resolve():
            parser.error("Output paths must not target the cache database")
    for name in ("timeout", "document_timeout", "uniprot_timeout"):
        if not math.isfinite(getattr(args, name)) or getattr(args, name) <= 0:
            parser.error(f"--{name.replace('_', '-')} must be finite and positive")
    if args.max_tokens <= 0:
        parser.error("--max-tokens must be positive")
    if args.limit <= 0 or args.top_k <= 0:
        parser.error("--limit and --top-k must be positive")

    experiment_id = str(uuid.uuid4())
    metrics = RunMetrics()
    configuration = None
    try:
        if args.log_file and args.export and Path(args.log_file).resolve() == Path(args.export).resolve():
            parser.error("--log-file and --export must use different paths")
        configuration = configure_logging(experiment_id, args.log_level, args.log_file)
        logger.info("event=run_started mode=%s", args.mode)
        if args.clear_cache:
            cache = LocalCache(args.cache_config, metrics)
            try:
                print(f"Cache entries cleared: {cache.clear()}")
            finally:
                cache.close()
        else:
            if args.export:
                from experiment import validate_export_destination

                validate_export_destination(args.export)
            _run(args, metrics, experiment_id)
        logger.info("event=run_finished")
    except KeyboardInterrupt:
        _report_failure(configuration, experiment_id, "WARNING", "Execution interrupted")
        raise SystemExit(130) from None
    except Exception as error:
        # Never log arbitrary exception strings, chained exceptions, or locals:
        # Requests and third-party errors may contain credentials and full URLs.
        message = f"Execution failed (type={type(error).__name__})"
        if isinstance(error, requests.HTTPError) and isinstance(getattr(error.response, "status_code", None), int):
            message += f" HTTP status={error.response.status_code}"
        if configuration is None:
            message = f"Cannot initialize application logs (type={type(error).__name__})"
        _report_failure(configuration, experiment_id, "ERROR", message)
        if configuration is not None and not isinstance(error, LoggingFailure):
            try:
                for frame in traceback.extract_tb(error.__traceback__):
                    logger.debug("event=error_location module=%s function=%s line=%s",
                                 Path(frame.filename).stem, frame.name, frame.lineno)
            except LoggingFailure:
                pass
        raise SystemExit(1) from None
    finally:
        if configuration is not None:
            pending_error = sys.exc_info()[0] is not None
            try:
                close_logging(configuration)
            except LoggingFailure:
                _report_failure(None, experiment_id, "ERROR", "Cannot close application logs")
                if not pending_error:
                    raise SystemExit(1) from None


def _report_failure(configuration, experiment_id, level, message):
    """Fall back directly to stderr only when the configured handlers fail."""
    if configuration is not None:
        try:
            logger.log(getattr(logging, level), "%s", message)
            return
        except LoggingFailure:
            pass
    print(f"{utc_timestamp()} {level} bionoesis.main experiment_id={experiment_id} {message}", file=sys.stderr)


def _run(args, metrics, experiment_id):
    """Run preflight and the historical pipeline, then present retained results."""
    logger.info("Checking Ollama availability...")
    preflight_start = time.perf_counter()
    endpoint = OLLAMA_URL.rsplit("/", 1)[0] + "/tags"
    try:
        tags_response = metrics.request("Ollama", "model_check", "GET", endpoint,
                                        lambda: requests.get(endpoint, timeout=5))
        tags_response.raise_for_status()
    except requests.RequestException:
        try:
            logger.error("Ollama is unavailable. Start Ollama and try again.")
        except LoggingFailure:
            pass
        raise
    finally:
        metrics.preflight_duration = time.perf_counter() - preflight_start
    logger.info("Ollama is available.")
    available_models = {
        model["name"] for model in tags_response.json().get("models", [])
    }
    if args.model not in available_models:
        logger.error("Requested model is not available. Install the selected model with ollama pull.")
        raise SystemExit(1)

    logger.info("Starting pipeline.")
    passages = []
    structured = None
    hybrid_context = None
    pipeline_start = time.perf_counter()
    timestamp = datetime.now(timezone.utc).isoformat()
    metrics.pipeline_start = pipeline_start
    streamed_output = False

    def display_chunk(fragment):
        nonlocal streamed_output
        if not streamed_output:
            print("\n--- Answer (streaming) ---", flush=True)
            streamed_output = True
        print(fragment, end="", flush=True)

    generation_options = {"stream": args.stream, "on_chunk": display_chunk if args.stream else None}
    cache = LocalCache(args.cache_config, metrics) if args.mode != "direct" else None
    if cache is not None:
        generation_options["cache"] = cache
    try:
        metrics.sample_memory("pipeline_start")
        if args.mode == "hybrid":
            from hybrid import answer_hybrid

            result, hybrid_context = answer_hybrid(
                args.question, args.protein, model=args.model,
                limit=args.limit, abstracts_only=args.abstracts_only, top_k=args.top_k,
                language=args.language, timeout=args.timeout, max_tokens=args.max_tokens,
                document_timeout=args.document_timeout, uniprot_timeout=args.uniprot_timeout,
                metrics=metrics, **generation_options,
            )
            passages = hybrid_context.passages
            structured = hybrid_context.protein
        elif args.mode == "document":
            from document import answer_document

            result, passages = answer_document(
                args.question, args.protein, model=args.model,
                limit=args.limit, abstracts_only=args.abstracts_only, top_k=args.top_k,
                language=args.language,
                timeout=args.timeout,
                max_tokens=args.max_tokens,
                document_timeout=args.document_timeout,
                metrics=metrics, **generation_options,
            )
        elif args.mode == "graph":
            from graph import answer_graph

            result, structured = answer_graph(
                args.question, args.protein, model=args.model, language=args.language,
                timeout=args.timeout, max_tokens=args.max_tokens,
                uniprot_timeout=args.uniprot_timeout,
                metrics=metrics, **generation_options,
            )
        else:
            result = answer_direct(
                args.question, args.protein, model=args.model, language=args.language,
                timeout=args.timeout,
                max_tokens=args.max_tokens,
                metrics=metrics, **generation_options,
            )
    finally:
        if cache is not None:
            cache.close()
        pipeline_duration = time.perf_counter() - pipeline_start
        # Final logging must not hide an error already propagating from the pipeline.
        pending_error = sys.exc_info()[0] is not None
        try:
            if streamed_output:
                try:
                    print(flush=True)
                except (OSError, UnicodeError):
                    if not pending_error:
                        raise
            metrics.sample_memory("pipeline_end")
            logger.info("event=pipeline_finished duration_seconds=%.6f outcome=%s", pipeline_duration,
                        "error_or_interruption" if pending_error else "returned")
        except LoggingFailure:
            if not pending_error:
                raise
    experiment = None
    if args.show_context or args.export:
        from experiment import build_experiment, show_context

        experiment = build_experiment(args, result, passages, structured, hybrid_context,
                                      pipeline_duration, timestamp, metrics=metrics,
                                      experiment_id=experiment_id)
        if args.show_context:
            show_context(experiment)
    print(f"\nExperiment ID: {experiment_id}")
    print(f"Pipeline duration: {pipeline_duration:.2f} s")
    print(f"Ollama preflight HTTP check: {metrics.preflight_duration:.6f} s (outside pipeline)")
    first_response = metrics.time_to_first_response_seconds
    print(f"Pipeline to first response: {first_response:.6f} s" if first_response is not None
          else "Pipeline to first response: unavailable")
    print("\n--- Application metrics (inclusive durations; do not sum nested stages) ---")
    for name, duration in metrics.stage_durations.items():
        print(f"{name}: {duration:.6f} s" if duration is not None else f"{name}: unavailable / not applicable")
    memory = metrics.memory_summary()
    for label, key in (("Python RSS maximum observed", "python_rss_max_observed_bytes"),
                       ("System available memory minimum observed", "system_available_min_observed_bytes"),
                       ("Swap used maximum observed", "swap_used_max_observed_bytes")):
        value = memory[key]
        print(f"{label}: {value} bytes" if value is not None else f"{label}: unavailable")
    print("Memory scope: current Python process RSS and system snapshots; not transient peaks or Ollama profiling.")
    print(f"Retrieval statistics: {metrics.statistics}")
    print(f"Cache: {metrics.cache_summary()}")
    print(f"Context characters: {len(result.context) if result is not None and result.context is not None else None}")
    print(f"Prompt characters: {len(result.prompt) if result is not None and result.prompt is not None else None}")
    if hybrid_context is not None:
        print(f"Hybrid prompt characters: {hybrid_context.prompt_characters}")
        print(f"Passages included: {len(passages)} | omitted for context size: {hybrid_context.omitted_passages}")
        print(f"Annotations included: {len(structured.knowledge)} | omitted for context size: {structured.omitted_count}")
    if structured is not None:
        print("\n--- Retrieved structured sources (annotation numbers) ---")
        print(f"{structured.accession} | {structured.name} | {structured.gene}")
        print(f"{structured.organism} (9606) | Reviewed: {structured.reviewed}")
        print(structured.url)
        if structured.omitted_count:
            print(f"Annotations omitted for context size: {structured.omitted_count}")
        for i, item in enumerate(structured.knowledge, 1):
            label = f"G{i}" if hybrid_context is not None else str(i)
            print(f"[{label}] {item.category}: {item.value}")
            print(f"    UniProt field: {item.field}")
            for evidence in item.evidence:
                print(f"    Evidence: {evidence}")
    if result is None:
        logger.info("No answer generated: no evidence available in the context.")
        if args.export:
            write_export(args.export, experiment)
        return
    if not args.stream:
        print()
        print(result.answer)
    if result.done_reason == "length":
        logger.warning("Response stopped at the token limit and may be incomplete. Increase --max-tokens if needed.")
    if passages:
        print("\n--- Retrieved references (passage numbers) ---")
        for i, passage in enumerate(passages, 1):
            doc = passage.document
            label = f"D{i}" if hybrid_context is not None else str(i)
            print(f"[{label}] {doc.title} ({doc.year}) — {doc.authors}")
            print(f"    {doc.identifier} | {doc.content_type} | score: {passage.score:.3f}")
            print(f"    {doc.url}")
            if doc.doi:
                print(f"    DOI: {doc.doi}")
    print("\n--- Generation metrics ---")
    print(f"Model: {result.model}")
    ttft = result.time_to_first_token_seconds
    print(f"Client time to first token (approximation): {ttft:.6f} s" if ttft is not None
          else "Client time to first token (approximation): unavailable")
    for label, value in (("Ollama total duration", result.total_duration),
                         ("Ollama load duration", result.load_duration),
                         ("Ollama prompt evaluation duration", result.prompt_eval_duration),
                         ("Ollama output evaluation duration", result.eval_duration)):
        print(f"{label}: {value:.2f} s" if value is not None else f"{label}: unavailable")
    print(f"Prompt tokens: {result.prompt_eval_count}")
    print(f"Generated tokens: {result.eval_count}")
    if result.tokens_per_second is not None:
        print(f"Generation speed: {result.tokens_per_second:.2f} tokens/s")
    else:
        print("Generation speed: unavailable")
    if args.export:
        write_export(args.export, experiment)


def write_export(path, experiment):
    """Report export failures without hiding the generated answer."""
    from experiment import export_experiment

    try:
        export_experiment(path, experiment)
    except (OSError, ValueError, TypeError, UnicodeError) as error:
        logger.error("Cannot export experiment (type=%s).", type(error).__name__)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
