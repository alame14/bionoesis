"""Conservative identifier-based publication grouping; no semantic inference."""

import re


def identifiers(record):
    doi = str(record.get("doi") or "").strip().lower()
    doi = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", doi).strip()
    # Keep source DOI strings for display; only credible identifiers form edges.
    doi = doi if re.fullmatch(r"10\.[^\s/]+/\S+", doi) else ""
    source = record.get("source", "MED")
    pmid = str(record.get("pmid") or (record.get("id", "") if source == "MED" else "")).strip()
    pmid = str(int(pmid)) if pmid.isascii() and pmid.isdigit() else ""
    pmcid = str(record.get("pmcid") or (record.get("id", "") if source == "PMC" else "")).strip().upper()
    match = re.fullmatch(r"PMC(\d+)", pmcid)
    pmcid = "PMC" + str(int(match[1])) if match else ""
    return {"doi": doi or None, "pmid": pmid or None, "pmcid": pmcid or None}


def source_record(record):
    source, identifier = record.get("source", "MED"), record.get("id", "")
    return {"source": source, "identifier": identifier,
            "url": f"https://europepmc.org/article/{source}/{identifier}",
            "identifiers": identifiers(record)}


def deduplicate(records):
    """Resolve complete connected components before merging, so conflicts cannot
    be hidden by the order of pairwise unions. Conflicting components stay split.
    """
    parent = list(range(len(records)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    seen = {}
    ids = [identifiers(record) for record in records]
    for index, values in enumerate(ids):
        for kind, value in values.items():
            if not value:
                continue
            key = (kind, value)
            if key in seen:
                parent[find(index)] = find(seen[key])
            seen[key] = index
    components = {}
    for index in range(len(records)):
        components.setdefault(find(index), []).append(index)
    output, conflicts, groups = [], [], []

    def merge(indices):
        # Full text is fetched later; select the most complete available abstract.
        ranked = sorted(indices, key=lambda i: (-len(records[i].get("abstractText") or ""),
            -sum(bool(records[i].get(key)) for key in ("title", "authorString", "pubYear")),
            str(records[i].get("source", "MED")), str(records[i].get("id", "")), i))
        combined = dict(records[ranked[0]])
        for index in ranked:
            for key, value in records[index].items():
                if not combined.get(key) and value:
                    combined[key] = value
        combined["_identifiers"] = {kind: next((ids[i][kind] for i in indices if ids[i][kind]), None)
                                     for kind in ("doi", "pmid", "pmcid")}
        combined["pmcid"] = combined["_identifiers"]["pmcid"]
        combined["_source_records"] = [source_record(records[i]) for i in indices]
        output.append((min(indices), combined))

    for indices in components.values():
        values = {kind: sorted({ids[i][kind] for i in indices if ids[i][kind]})
                  for kind in ("doi", "pmid", "pmcid")}
        if any(len(items) > 1 for items in values.values()):
            conflicts.append({"record_indices": indices, "identifiers": values})
            for index in indices:
                merge([index])
        else:
            merge(indices)
            if len(indices) > 1:
                groups.append({"record_indices": indices, "identifiers": values})
    output.sort(key=lambda pair: pair[0])
    result = [record for _, record in output]
    return result, {"records_received": len(records), "publications_retained": len(result),
                    "duplicates_removed": len(records) - len(result), "groups": groups, "conflicts": conflicts}
