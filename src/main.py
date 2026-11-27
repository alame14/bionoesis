"""Command-line entry point for BioNoesis retrieval modes."""

import argparse
import sys
import time
from datetime import datetime, timezone

from direct import answer_direct
from llm import DEFAULT_MODEL, OLLAMA_URL
import requests


def main() -> None:
    parser = argparse.ArgumentParser(description="Ask a protein question with local generation.")
    parser.add_argument("--question", required=True, help="Question about the protein")
    parser.add_argument("--protein", required=True, help="Explicit protein identifier, e.g. ANXA2")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model to use")
    parser.add_argument("--timeout", type=float, default=300,
                        help="Ollama generation timeout in seconds (default: 300)")
    parser.add_argument("--max-tokens", type=int, default=1024,
                        help="Maximum generated tokens (default: 1024)")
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
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.document_timeout <= 0:
        parser.error("--document-timeout must be positive")
    if args.uniprot_timeout <= 0:
        parser.error("--uniprot-timeout must be positive")
    if args.max_tokens <= 0:
        parser.error("--max-tokens must be positive")
    if args.limit <= 0 or args.top_k <= 0:
        parser.error("--limit and --top-k must be positive")

    print("[INFO] Checking Ollama availability...", file=sys.stderr, flush=True)
    try:
        tags_response = requests.get(
            OLLAMA_URL.rsplit("/", 1)[0] + "/tags", timeout=5
        )
        tags_response.raise_for_status()
    except requests.RequestException as error:
        print(
            f"[ERROR] Ollama is unavailable ({error}). Start Ollama and try again.",
            file=sys.stderr,
        )
        raise SystemExit(1) from error
    print("[INFO] Ollama is available.", file=sys.stderr, flush=True)
    available_models = {
        model["name"] for model in tags_response.json().get("models", [])
    }
    if args.model not in available_models:
        print(
            f"[ERROR] Model '{args.model}' is not available. "
            f"Install it with: ollama pull {args.model}",
            file=sys.stderr,
        )
        raise SystemExit(1)

    print(
        f"[INFO] Analyzing question for {args.protein}...",
        file=sys.stderr,
        flush=True,
    )
    passages = []
    structured = None
    hybrid_context = None
    pipeline_start = time.perf_counter()
    timestamp = datetime.now(timezone.utc).isoformat()
    try:
        if args.mode == "hybrid":
            from hybrid import answer_hybrid

            result, hybrid_context = answer_hybrid(
                args.question, args.protein, model=args.model,
                limit=args.limit, abstracts_only=args.abstracts_only, top_k=args.top_k,
                language=args.language, timeout=args.timeout, max_tokens=args.max_tokens,
                document_timeout=args.document_timeout, uniprot_timeout=args.uniprot_timeout,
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
            )
        elif args.mode == "graph":
            from graph import answer_graph

            result, structured = answer_graph(
                args.question, args.protein, model=args.model, language=args.language,
                timeout=args.timeout, max_tokens=args.max_tokens,
                uniprot_timeout=args.uniprot_timeout,
            )
        else:
            result = answer_direct(
                args.question, args.protein, model=args.model, language=args.language,
                timeout=args.timeout,
                max_tokens=args.max_tokens,
            )
    except (requests.RequestException, ValueError) as error:
        print(f"[ERROR] Request failed: {error}", file=sys.stderr)
        print(f"Pipeline duration: {time.perf_counter() - pipeline_start:.2f} s", file=sys.stderr)
        raise SystemExit(1) from error
    pipeline_duration = time.perf_counter() - pipeline_start
    experiment = None
    if args.show_context or args.export:
        from experiment import build_experiment, show_context

        experiment = build_experiment(args, result, passages, structured, hybrid_context,
                                      pipeline_duration, timestamp)
        if args.show_context:
            show_context(experiment)
    print(f"\nPipeline duration: {pipeline_duration:.2f} s")
    if hybrid_context is not None:
        print(f"Hybrid prompt characters: {hybrid_context.prompt_characters}")
        print(f"Passages included: {len(passages)} | omitted for context size: {hybrid_context.omitted_passages}")
        print(f"Annotations included: {len(structured.knowledge)} | omitted for context size: {structured.omitted_count}")
        if bool(passages) != bool(structured.knowledge):
            source = "Europe PMC" if passages else "UniProt"
            print(f"[WARNING] Hybrid answer relies on a single knowledge source: {source}.")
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
        print("[INFO] No answer generated: no evidence available in the context.", file=sys.stderr)
        if args.export:
            write_export(args.export, experiment)
        return
    print()
    print(result.answer)
    if result.done_reason == "length":
        print(
            "[WARNING] Response stopped at the token limit and may be incomplete. "
            "Increase --max-tokens if needed.",
            file=sys.stderr, flush=True,
        )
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
    print(f"Ollama total duration: {result.total_duration:.2f} s")
    print(f"Generated tokens: {result.eval_count}")
    if result.eval_duration > 0:
        print(f"Generation speed: {result.eval_count / result.eval_duration:.2f} tokens/s")
    if args.export:
        write_export(args.export, experiment)


def write_export(path, experiment):
    """Report export failures without hiding the generated answer."""
    from experiment import export_experiment

    try:
        export_experiment(path, experiment)
    except (OSError, ValueError, TypeError, UnicodeError) as error:
        print(f"[ERROR] Cannot export experiment to '{path}': {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
