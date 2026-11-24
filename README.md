# BioNoesis

**Exploring Biological Knowledge with Small Language Models and Hybrid Retrieval**

## Overview

BioNoesis is an experimental question-answering system designed to explore
biological knowledge by combining structured knowledge, scientific literature,
semantic search, and locally executed Small Language Models (SLMs).

The project investigates hybrid Retrieval-Augmented Generation (RAG)
architectures, with an initial focus on human proteins.

## Objectives

- Combine structured knowledge and scientific literature.
- Explore hybrid RAG and GraphRAG approaches.
- Generate grounded answers using local language models.
- Preserve knowledge provenance and source traceability.
- Evaluate retrieval strategies and computational performance.

## Retrieval Modes

Four modes are planned:

- `direct`: generation without external knowledge.
- `document`: document retrieval and semantic search.
- `graph`: structured knowledge retrieval.
- `hybrid`: combination of document and structured knowledge retrieval.

## Knowledge Sources

Initial knowledge sources:

- UniProt
- Europe PMC

## Technologies

- Python
- Ollama
- Sentence Transformers
- RDFLib
- RDF / SPARQL
- REST APIs

## Project Status

Early development.

Current milestone: **v0.1.0 — Hybrid RAG Prototype**

## Disclaimer

BioNoesis is an experimental research prototype, not a clinical
decision-support system.