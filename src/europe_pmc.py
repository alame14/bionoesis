"""Retrieve scientific abstracts and available full texts from Europe PMC."""

from dataclasses import dataclass, field
import logging
from html.parser import HTMLParser
from xml.etree import ElementTree

import requests
from instrumentation import RunMetrics
from source_client import acquire, provenance, request_source
from publications import deduplicate

BASE_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest"
logger = logging.getLogger("bionoesis.europe_pmc")


def normalize_abstract(text):
    """Decode HTML without inserting spaces inside scientific inline formulas."""
    class TextParser(HTMLParser):
        blocks = {"p", "div", "br", "section", "li", "h1", "h2", "h3", "tr"}

        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts = []

        def handle_data(self, data):
            self.parts.append(data)

        def handle_starttag(self, tag, attrs):
            if tag in self.blocks and self.parts and not self.parts[-1].endswith((" ", "\n", "\t")):
                self.parts.append(" ")

        def handle_endtag(self, tag):
            self.handle_starttag(tag, [])

    parser = TextParser()
    parser.feed(text)
    parser.close()
    return "".join(parser.parts).strip()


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
    content_selection: dict = field(default_factory=dict)


def extract_full_text(payload):
    """Return a nonempty JATS article body, None when legitimately unavailable."""
    root = ElementTree.fromstring(payload)
    if root.tag.rsplit("}", 1)[-1] != "article":
        raise ValueError("Expected an article XML response")
    body = next((element for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "body"), None)
    if body is None:
        return None
    return " ".join(" ".join(body.itertext()).split()) or None


def request_document(url: str, timeout: float, params=None, metrics: RunMetrics | None = None):
    """Fetch a Europe PMC resource using the shared bounded transport policy."""
    metrics = metrics or RunMetrics()
    operation = "document_search" if params is not None else "full_text"
    stage = "document_search_requests" if params is not None else "document_full_text_requests"
    return request_source("Europe PMC", operation, url, params, timeout, metrics, stage)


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
             "passage_embeddings_reused": None, "query_embeddings_calculated": None,
             "query_embeddings_reused": None,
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
            for item in value["resultList"]["result"]:
                for name in ("id", "source", "title", "authorString", "pubYear", "doi", "pmcid", "pmid", "abstractText"):
                    if item.get(name) is not None and not isinstance(item[name], str):
                        raise ValueError("Invalid Europe PMC metadata")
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
    with metrics.stage("document_deduplication"):
        records, metrics.deduplication = deduplicate(records)
    if metrics.deduplication["conflicts"]:
        logger.warning("event=publication_identifier_conflict components=%s", len(metrics.deduplication["conflicts"]))
    logger.info("event=publications_deduplicated removed=%s retained=%s",
                metrics.deduplication["duplicates_removed"], len(records))
    documents = []
    exhausted_error = None
    for record in records:
        metrics.checkpoint()
        document_provenance = [provenance(search_operation)]
        with metrics.stage("document_preparation"):
            identifier = record.get("id", "")
            source = record.get("source", "MED")
            abstract = record.get("abstractText") or ""
            if abstract:
                abstract = normalize_abstract(abstract)
            text, content_type = abstract, "abstract"
            pmcid = record.get("pmcid")
            selection = {"requested": "abstract" if abstracts_only else "full_text_preferred",
                         "selected": "abstract", "reason": "abstracts_only" if abstracts_only else "no_pmcid"}
        if not abstracts_only and pmcid:
            logger.info("Fetching full text.")
            endpoint = f"{BASE_URL}/{pmcid}/fullTextXML"
            operation_index = len(metrics.retrieval_operations)
            try:
                full_xml, full_operation = acquire("Europe PMC", "full_text", endpoint, None,
                    lambda: request_document(endpoint, document_timeout, metrics=metrics),
                    lambda payload: extract_full_text(payload) is not None, cache=cache, metrics=metrics, xml=True)
            except requests.RequestException as error:
                if len(metrics.retrieval_operations) <= operation_index:
                    raise
                full_operation = metrics.retrieval_operations[operation_index]
                if full_operation["unavailable_reason"] != "transient_retries_exhausted":
                    raise
                metrics.checkpoint()
                exhausted_error = error
                full_xml = None
            document_provenance.append(provenance(full_operation))
            if full_xml is None:
                selection["reason"] = full_operation.get("unavailable_reason", "unavailable")
                logger.warning("Full text unavailable; reason=%s operation_id=%s",
                               selection["reason"], full_operation["operation_id"])
            else:
                with metrics.stage("document_preparation"):
                    text = extract_full_text(full_xml)
                    content_type = "full text"
                    selection.update(selected="full text", reason="usable_body")
        if not abstracts_only and content_type == "abstract":
            operation_id = full_operation["operation_id"] if pmcid else search_operation["operation_id"]
            kind = "full_text_fallback" if text.strip() else "full_text_excluded"
            metrics.degrade(kind, "Europe PMC", operation_id, selection["reason"])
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
                identifiers=record["_identifiers"], source_records=record["_source_records"],
                content_selection=selection,
            )
            documents.append(document)
            stats["documents_retrieved"] += 1
            stats["document_characters"] += len(text)
            stats["full_text_documents" if content_type == "full text" else "abstract_documents"] += 1
        logger.info("Retrieved document: %s, %s characters.", content_type, len(text))
    metrics.checkpoint()
    if not documents and exhausted_error is not None:
        raise exhausted_error
    logger.info("Retrieved %s documents, %s characters total.", len(documents), stats["document_characters"])
    return documents
