"""Command-line entry point for BioNoesis direct mode."""

import argparse
import sys

from direct import answer_direct
from llm import DEFAULT_MODEL, OLLAMA_URL
import requests


def main() -> None:
    parser = argparse.ArgumentParser(description="Ask a protein question in direct mode.")
    parser.add_argument("--question", required=True, help="Question about the protein")
    parser.add_argument("--protein", required=True, help="Explicit protein identifier, e.g. ANXA2")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model to use")
    args = parser.parse_args()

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
    result = answer_direct(args.question, args.protein, model=args.model)
    print()
    print(result.answer)
    print("\n--- Generation metrics ---")
    print(f"Model: {result.model}")
    print(f"Total duration: {result.total_duration:.2f} s")
    print(f"Generated tokens: {result.eval_count}")
    if result.eval_duration > 0:
        print(f"Generation speed: {result.eval_count / result.eval_duration:.2f} tokens/s")


if __name__ == "__main__":
    main()
