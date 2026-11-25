"""Retrieve scientific abstracts and available full texts from Europe PMC."""

from dataclasses import dataclass
import sys
import time
from xml.etree import ElementTree

import requests

BASE_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest"


@dataclass
class Document:
    """Scientific document with its source reference."""

    identifier: str
    title: str
    authors: str
    year: str
    url: str
    text: str
    content_type: str
    doi: str = ""


def log(message: str) -> None:
    """Report technical progress immediately."""
    print(f"[INFO] {message}", file=sys.stderr, flush=True)


def request_document(url: str, timeout: float, params=None):
    """Fetch a resource with one retry for transient transport failures."""
    for attempt in range(2):
        start = time.perf_counter()
        try:
            response = requests.get(url, params=params, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as error:
            elapsed = time.perf_counter() - start
            log(f"Europe PMC request failed after {elapsed:.2f} s (attempt {attempt + 1}/2).")
            if attempt == 0:
                log("Retrying Europe PMC request in 2 seconds...")
                time.sleep(2)
                continue
            raise requests.RequestException(
                f"Europe PMC document request failed after 2 attempts "
                f"(document timeout: {timeout:g} seconds): {error}"
            ) from error
        log(f"Europe PMC response received in {time.perf_counter() - start:.2f} s.")
        return response


def retrieve_documents(
    protein: str, question: str, limit: int = 10, abstracts_only: bool = False,
    document_timeout: float = 60,
) -> list[Document]:
    """Search Europe PMC, preferring available full text unless disabled."""
    if limit <= 0:
        raise ValueError("Document limit must be positive")
    if document_timeout <= 0:
        raise ValueError("Document timeout must be positive")
    # Keep the protein mandatory; English scientific terms can be supplied
    # in the question without requiring translation or intent detection.
    escaped_protein = protein.replace('"', " ")
    escaped_question = question.replace('"', " ")
    query = f'"{escaped_protein}" AND ({escaped_question})'
    log(f"Searching Europe PMC: {query} (limit: {limit})")
    response = request_document(
        f"{BASE_URL}/search",
        params={"query": query, "format": "json", "resultType": "core", "pageSize": limit},
        timeout=document_timeout,
    )
    response.raise_for_status()
    records = response.json().get("resultList", {}).get("result", [])
    if not records:
        log("No results for protein and question; retrying with protein only (semantic ranking follows).")
        response = request_document(
            f"{BASE_URL}/search",
            params={"query": f'"{escaped_protein}"', "format": "json", "resultType": "core", "pageSize": limit},
            timeout=document_timeout,
        )
        response.raise_for_status()
        records = response.json().get("resultList", {}).get("result", [])
    log(f"Europe PMC returned {len(records)} records.")
    documents = []
    for record in records:
        identifier = record.get("id", "")
        source = record.get("source", "MED")
        abstract = record.get("abstractText", "")
        if abstract:
            abstract = " ".join(ElementTree.fromstring(f"<root>{abstract}</root>").itertext())
        text, content_type = abstract, "abstract"
        pmcid = record.get("pmcid")
        if not abstracts_only and pmcid:
            log(f"Fetching full text for {pmcid}...")
            full_response = request_document(
                f"{BASE_URL}/{pmcid}/fullTextXML", timeout=document_timeout
            )
            if full_response.status_code in (403, 404):
                log(f"Full text unavailable for {pmcid}; using abstract if available.")
            else:
                full_response.raise_for_status()
                root = ElementTree.fromstring(full_response.content)
                body = root.find(".//body")
                if body is not None:
                    text = " ".join(" ".join(body.itertext()).split())
                    content_type = "full text"
        if not text.strip():
            log(f"Skipping {source}:{identifier}: no accessible text.")
            continue
        document = Document(
            identifier=f"{source}:{identifier}", title=record.get("title", "Untitled"),
            authors=record.get("authorString", ""), year=record.get("pubYear", ""),
            url=f"https://europepmc.org/article/{source}/{identifier}",
            text=text, content_type=content_type, doi=record.get("doi", ""),
        )
        documents.append(document)
        log(f"Retrieved {document.identifier}: {content_type}, {len(text)} characters.")
    log(f"Retrieved {len(documents)} documents, {sum(len(d.text) for d in documents)} characters total.")
    return documents
