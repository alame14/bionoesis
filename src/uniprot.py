"""Human protein resolution and traceable annotations from UniProt REST."""

from dataclasses import dataclass, field as dataclass_field
import logging
import re

import requests
from errors import ProteinResolutionError
from instrumentation import RunMetrics
from source_client import acquire, provenance, request_source

BASE_URL = "https://rest.uniprot.org/uniprotkb"
CATEGORIES = ("FUNCTION", "SUBCELLULAR LOCATION", "PATHWAY", "DISEASE", "GO", "Reactome")
logger = logging.getLogger("bionoesis.uniprot")


@dataclass
class Knowledge:
    """One annotation with its original field and evidence qualifiers."""

    category: str
    value: str
    field: str
    evidence: list[dict] = dataclass_field(default_factory=list)


@dataclass
class Protein:
    """Resolved human protein and annotations from its UniProt entry."""

    accession: str
    name: str
    gene: str
    organism: str
    reviewed: bool
    knowledge: list[Knowledge]
    omitted_count: int = 0
    provenance: list[dict] = dataclass_field(default_factory=list)

    @property
    def url(self) -> str:
        return f"https://www.uniprot.org/uniprotkb/{self.accession}/entry"


def parse_entry(entry: dict) -> Protein:
    """Extract selected annotations without inferring missing relationships."""
    organism = entry.get("organism")
    if not isinstance(organism, dict) or type(organism.get("taxonId")) is not int:
        raise ValueError("Invalid UniProt organism metadata")
    if organism["taxonId"] != 9606:
        logger.error("The UniProt entry is not a human protein (taxon 9606).")
        raise ProteinResolutionError("The UniProt entry is not a human protein (taxon 9606).")
    knowledge = []

    def add(category, item, path):
        if item.get("value"):
            knowledge.append(Knowledge(category, item["value"], path, item.get("evidences", [])))

    for i, comment in enumerate(entry.get("comments", [])):
        category = comment.get("commentType")
        if category not in CATEGORIES:
            continue
        path = f"comments[{i}]"
        for j, text in enumerate(comment.get("texts", [])):
            add(category, text, f"{path}.texts[{j}]")
        if category == "SUBCELLULAR LOCATION":
            for j, location in enumerate(comment.get("subcellularLocations", [])):
                parts = [f"{key}: {location[key]['value']}"
                         for key in ("location", "topology", "orientation")
                         if location.get(key, {}).get("value")]
                evidence = [proof for key in ("location", "topology", "orientation")
                            for proof in location.get(key, {}).get("evidences", [])]
                if parts:
                    knowledge.append(Knowledge(category, "; ".join(parts),
                        f"{path}.subcellularLocations[{j}]", evidence))
        if category == "DISEASE" and comment.get("disease"):
            disease = comment["disease"]
            knowledge.append(Knowledge(category,
                f"{disease.get('diseaseId', '')}: {disease.get('description', '')}",
                f"{path}.disease", comment.get("evidences", [])))
    for i, reference in enumerate(entry.get("uniProtKBCrossReferences", [])):
        category = reference.get("database")
        if category in ("GO", "Reactome"):
            properties = "; ".join(f"{p['key']}: {p['value']}" for p in reference.get("properties", []))
            knowledge.append(Knowledge(category, f"{reference['id']} — {properties}",
                f"uniProtKBCrossReferences[{i}]", reference.get("evidences", [])))
    description = entry.get("proteinDescription", {})
    name = description.get("recommendedName", {}).get("fullName", {}).get("value", "")
    if not name:
        alternatives = description.get("submissionNames", [])
        name = alternatives[0].get("fullName", {}).get("value", "") if alternatives else ""
    genes = entry.get("genes", [])
    return Protein(entry["primaryAccession"], name,
        genes[0].get("geneName", {}).get("value", "") if genes else "",
        entry["organism"]["scientificName"],
        entry.get("entryType") == "UniProtKB reviewed (Swiss-Prot)", knowledge)


def retrieve_protein(identifier: str, timeout: float = 60, metrics: RunMetrics | None = None, *, cache=None) -> Protein:
    """Resolve an accession or exact gene symbol; never choose an ambiguous hit."""
    if timeout <= 0:
        raise ValueError("UniProt timeout must be positive")
    metrics = metrics or RunMetrics()

    def fetch(url, params=None):
        def network():
            return request_source("UniProt", "protein_search" if params else "protein_entry", url,
                                  params, timeout, metrics, "structured_requests")
        def validate(value):
            if not isinstance(value, dict):
                raise ValueError("Invalid UniProt response")
            if params is not None:
                if not isinstance(value.get("results"), list):
                    raise ValueError("Invalid UniProt results")
                for item in value["results"]:
                    parse_entry(item)
            else:
                parse_entry(value)
        return acquire("UniProt", "protein_search" if params else "protein_entry", url, params,
                       network, validate, cache=cache, metrics=metrics)

    def parse(data, operation):
        with metrics.stage("structured_parsing"):
            protein = parse_entry(data)
            protein.provenance = [provenance(operation)]
        metrics.statistics["structured"] = {
            "annotations_retrieved": len(protein.knowledge),
            "annotations_by_category": {category: sum(item.category == category for item in protein.knowledge)
                                        for category in CATEGORIES},
        }
        return protein

    identifier = identifier.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]*", identifier):
        logger.error("Provide an exact gene symbol or UniProt accession.")
        raise ProteinResolutionError("Provide an exact gene symbol or UniProt accession.")
    accession = re.fullmatch(r"(?:[OPQ][0-9][A-Z0-9]{3}[0-9]|[A-NR-Z][0-9](?:[A-Z][A-Z0-9]{2}[0-9]){1,2})", identifier)
    if accession:
        try:
            data, operation = fetch(f"{BASE_URL}/{identifier}.json")
        except requests.HTTPError as error:
            if getattr(error.response, "status_code", None) == 404:
                raise ProteinResolutionError(f"No UniProt entry found for {identifier}.") from None
            raise
        return parse(data, operation)
    query = f"gene_exact:{identifier} AND organism_id:9606"
    data, operation = fetch(f"{BASE_URL}/search", params={
        "query": query + " AND reviewed:true", "format": "json", "size": 2,
    })
    entries = data.get("results", [])
    operation["outcome"] = "success" if entries else "empty"
    for trace in metrics.external_requests:
        if trace["request_id"] in operation["request_ids"] and trace["error_type"] is None:
            trace["result_count"] = len(entries)
    if not entries:
        data, operation = fetch(f"{BASE_URL}/search", params={
            "query": query, "format": "json", "size": 2,
        })
        entries = data.get("results", [])
        operation["outcome"] = "success" if entries else "empty"
        for trace in metrics.external_requests:
            if trace["request_id"] in operation["request_ids"] and trace["error_type"] is None:
                trace["result_count"] = len(entries)
    if not entries:
        logger.error("No human UniProt protein found for the supplied identifier.")
        raise ProteinResolutionError(f"No human UniProt protein found for {identifier}.")
    if len(entries) > 1:
        logger.error("Ambiguous protein; provide an explicit UniProt accession.")
        candidates = ", ".join(entry["primaryAccession"] for entry in entries)
        raise ProteinResolutionError(f"Ambiguous protein {identifier}; candidates include {candidates}. Provide an accession.")
    return parse(entries[0], operation)
