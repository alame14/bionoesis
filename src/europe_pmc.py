"""Retrieve scientific abstracts and available full texts from Europe PMC."""

from dataclasses import dataclass, field
import logging
import time
from xml.etree import ElementTree

import requests
from instrumentation import RunMetrics
from source_client import acquire, provenance

BASE_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest"
logger = logging.getLogger("bionoesis.europe_pmc")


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
    provenance: list[dict] = field(default_factory=list)
    identifiers: dict = field(default_factory=dict)
    source_records: list[dict] = field(default_factory=list)


def request_document(url: str, timeout: float, params=None, metrics: RunMetrics | None = None):
    """Fetch a resource with one retry for transient transport failures."""
    metrics = metrics or RunMetrics()
    operation = "document_search" if params is not None else "full_text"
    stage = "document_search_requests" if params is not None else "document_full_text_requests"
    for attempt in range(2):
        try:
            with metrics.stage(stage):
                response = metrics.request("Europe PMC", operation, "GET", url,
                                           lambda: requests.get(url, params=params, timeout=timeout),
                                           parameters=params, attempt=attempt + 1)
        except (requests.Timeout, requests.ConnectionError) as error:
            logger.warning("Europe PMC transport failure (attempt %s/2, type=%s).", attempt + 1, type(error).__name__)
            if attempt == 0:
                logger.warning("Retrying Europe PMC request in 2 seconds...")
                time.sleep(2)
                continue
            raise requests.RequestException(
                f"Europe PMC document request failed after 2 attempts "
                f"(document timeout: {timeout:g} seconds)"
            ) from None
        logger.info("Europe PMC response received in %.2f s.", metrics.external_requests[-1]["duration_seconds"])
        return response


def retrieve_documents(
    protein: str, question: str, limit: int = 10, abstracts_only: bool = False,
    document_timeout: float = 60,
    metrics: RunMetrics | None = None,
    *, cache=None,
) -> list[Document]:
    """Search Europe PMC, preferring available full text unless disabled."""
    if limit <= 0:
        raise ValueError("Document limit must be positive")
    if document_timeout <= 0:
        raise ValueError("Document timeout must be positive")
    metrics = metrics or RunMetrics()
    stats = {"documents_retrieved": 0, "documents_skipped_no_text": 0,
             "abstract_documents": 0, "full_text_documents": 0, "document_characters": 0,
             "passages_created": None, "passages_vectorized": None,
             "passages_semantically_selected": None}
    metrics.statistics["documentary"] = stats
    # Keep the protein mandatory; English scientific terms can be supplied
    # in the question without requiring translation or intent detection.
    escaped_protein = protein.replace('"', " ")
    escaped_question = question.replace('"', " ")
    query = f'"{escaped_protein}" AND ({escaped_question})'
    logger.info("Searching Europe PMC (limit: %s).", limit)
    def search(query):
        params = {"query": query, "format": "json", "resultType": "core", "pageSize": limit}
        def validate(value):
            if (not isinstance(value, dict) or not isinstance(value.get("resultList"), dict)
                    or not isinstance(value["resultList"].get("result"), list)
                    or not all(isinstance(item, dict) for item in value["resultList"]["result"])):
                raise ValueError("Invalid Europe PMC response")
        data, operation = acquire("Europe PMC", "document_search", f"{BASE_URL}/search", params,
            lambda: request_document(f"{BASE_URL}/search", document_timeout, params, metrics),
            validate, cache=cache, metrics=metrics)
        records = data.get("resultList", {}).get("result", [])
        operation["outcome"] = "success" if records else "empty"
        for trace in metrics.external_requests:
            if trace["request_id"] in operation["request_ids"] and trace["error_type"] is None:
                trace["result_count"] = len(records)
        return records, operation

    records, search_operation = search(query)
    if not records:
        logger.info("No results for protein and question; retrying with protein only (semantic ranking follows).")
        records, search_operation = search(f'"{escaped_protein}"')
    logger.info("Europe PMC returned %s records.", len(records))
    documents = []
    for record in records:
        document_provenance = [provenance(search_operation)]
        with metrics.stage("document_preparation"):
            identifier = record.get("id", "")
            source = record.get("source", "MED")
            abstract = record.get("abstractText", "")
            if abstract:
                abstract = " ".join(ElementTree.fromstring(f"<root>{abstract}</root>").itertext())
            text, content_type = abstract, "abstract"
            pmcid = record.get("pmcid")
        if not abstracts_only and pmcid:
            logger.info("Fetching full text.")
            endpoint = f"{BASE_URL}/{pmcid}/fullTextXML"
            full_xml, full_operation = acquire("Europe PMC", "full_text", endpoint, None,
                lambda: request_document(endpoint, document_timeout, metrics=metrics),
                ElementTree.fromstring, cache=cache, metrics=metrics, xml=True)
            document_provenance.append(provenance(full_operation))
            if full_xml is None:
                logger.warning("Full text unavailable; using abstract if available.")
            else:
                with metrics.stage("document_preparation"):
                    root = ElementTree.fromstring(full_xml)
                    body = root.find(".//body")
                    if body is not None:
                        text = " ".join(" ".join(body.itertext()).split())
                        content_type = "full text"
        if not text.strip():
            stats["documents_skipped_no_text"] += 1
            logger.info("Skipping a record without accessible text.")
            continue
        with metrics.stage("document_preparation"):
            document = Document(
                identifier=f"{source}:{identifier}", title=record.get("title", "Untitled"),
                authors=record.get("authorString", ""), year=record.get("pubYear", ""),
                url=f"https://europepmc.org/article/{source}/{identifier}",
                text=text, content_type=content_type, doi=record.get("doi", ""),
                provenance=document_provenance,
            )
            documents.append(document)
            stats["documents_retrieved"] += 1
            stats["document_characters"] += len(text)
            stats["full_text_documents" if content_type == "full text" else "abstract_documents"] += 1
        logger.info("Retrieved document: %s, %s characters.", content_type, len(text))
    logger.info("Retrieved %s documents, %s characters total.", len(documents), stats["document_characters"])
    return documents
