"""Identifier normalization, transitive grouping, conflicts and provenance."""

import pytest

from publications import identifiers, deduplicate


@pytest.mark.parametrize("doi", ["10.1234/AbC", " DOI: 10.1234/abc ", "https://doi.org/10.1234/ABC",
                                   "http://dx.doi.org/10.1234/abc"])
def test_doi_normalization(doi):
    assert identifiers({"doi": doi})["doi"] == "10.1234/abc"


def test_numeric_identifiers_are_normalized_without_guessing():
    assert identifiers({"source": "MED", "id": "00123", "pmcid": "pmc001"}) == {
        "doi": None, "pmid": "123", "pmcid": "PMC1"}
    assert identifiers({"source": "OTHER", "id": "123", "pmcid": "PMC1/other"}) == {
        "doi": None, "pmid": None, "pmcid": None}


@pytest.mark.parametrize("kind,value", [("doi", "10.1/example"), ("pmid", "1"), ("pmcid", "PMC1")])
def test_each_identifier_can_link_notices(kind, value):
    records = [{"id": "x", "source": "OTHER", kind: value, "abstractText": "short"},
               {"id": "y", "source": "OTHER", kind: value, "abstractText": "longer abstract"}]
    result, stats = deduplicate(records)
    assert len(result) == 1 and result[0]["abstractText"] == "longer abstract"
    assert len(result[0]["_source_records"]) == 2
    assert stats["duplicates_removed"] == 1 and not stats["conflicts"]
    assert all("_source_records" not in record for record in records)


def test_transitive_matches_preserve_all_identifiers():
    records = [{"source": "OTHER", "id": "a", "doi": "10.1/a"},
               {"source": "OTHER", "id": "b", "doi": "10.1/a", "pmid": "1"},
               {"source": "OTHER", "id": "c", "pmid": "1", "pmcid": "PMC1"}]
    result, stats = deduplicate(records)
    assert len(result) == 1 and stats["duplicates_removed"] == 2
    assert result[0]["_identifiers"] == {"doi": "10.1/a", "pmid": "1", "pmcid": "PMC1"}


def test_conflict_across_transitive_bridge_prevents_all_merges():
    records = [{"id": "1", "doi": "10.1/a"},
               {"id": "1", "pmcid": "PMC1"},
               {"id": "2", "pmcid": "PMC1"}]
    result, stats = deduplicate(records)
    assert len(result) == 3 and stats["duplicates_removed"] == 0
    assert stats["conflicts"][0]["identifiers"]["pmid"] == ["1", "2"]
    # Reversing input does not hide the conflict.
    assert len(deduplicate(list(reversed(records)))[0]) == 3


def test_missing_ids_never_merge_by_title():
    records = [{"title": "Same", "abstractText": "same"}] * 2
    result, stats = deduplicate(records)
    assert len(result) == 2 and stats["duplicates_removed"] == 0


def test_group_rank_is_first_input_rank_and_ties_are_stable():
    records = [{"id": "1", "title": "first"}, {"id": "2", "title": "second"},
               {"id": "1", "abstractText": "more complete"}]
    first = deduplicate(records)
    assert first == deduplicate(records)
    assert [item["id"] for item in first[0]] == ["1", "2"]
    assert first[0][0]["title"] == "first"
