"""Integration tests for the Evolved-local catalog projection."""

import contextlib
import logging
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "proxy"))

from backend import catalog_projection, catalog_validation, db, graph_enrichment, outbound, userscript_toolinfo  # noqa: E402
from backend.catalog_projection import STATUS_ERROR, STATUS_READY  # noqa: E402
from backend.models import (  # noqa: E402
    CanonicalToolCache,
    CatalogCuration,
    CatalogFacetValue,
    CatalogToolProjection,
    RepositoryAnalysisState,
    SourceAnalysisReport,
    ToolinfoDiscovery,
    ToolinfoSource,
    ToolinfoSourceItem,
    User,
    UserScriptDirectoryEntry,
    UserScriptPage,
    WikiProject,
    utcnow,
)
from backend.sync import REVIEW_APPROVED, SOURCE_WIKI_GADGET, SOURCE_WIKI_USERSCRIPT  # noqa: E402


@pytest.fixture(autouse=True)
def database():
    db.configure("sqlite://")
    db.init_schema()


def _canonical(name, **fields):
    now = utcnow()
    return CanonicalToolCache(
        tool_name=name,
        record={"name": name, "title": "Official title", **fields},
        source_url=f"https://toolhub.wikimedia.org/api/tools/{name}/",
        fetched_at=now,
        expires_at=now,
        stale_until=now,
    )


@pytest.mark.parametrize("invalid_url", ["javascript:alert(1)", "https://[broken.example/path", "https://example.test:bad/path"])
def test_projection_preserves_invalid_official_evidence_and_merges_valid_sources(invalid_url):
    now = utcnow()
    with db.session_scope() as s:
        s.add(_canonical("alpha", url=invalid_url, technology_used=["Python"]))
        source = ToolinfoSource(url="https://alpha.example/toolinfo.json", valid=True, last_fetched_at=now)
        s.add(source)
        s.flush()
        s.add(
            ToolinfoSourceItem(
                tool_name="alpha",
                source_id=source.id,
                source_url=source.url,
                payload={"url": "https://alpha.example", "technology_used": ["Django"]},
                last_seen_at=now,
            )
        )

    summary = catalog_projection.refresh_tool_names(["alpha"])

    assert summary == {"requested": 1, "refreshed": 1, "changed": 1, "errors": 0}
    payload = catalog_projection.projection_payload("alpha")
    assert payload["record"]["url"] == "https://alpha.example"
    assert payload["record"]["technology_used"] == ["Python", "Django"]
    assert payload["provenance"]["url"][0]["valid"] is False
    assert payload["provenance"]["url"][0]["effective"] is False
    assert payload["validation"]["url"]["invalidEvidenceCount"] == 1
    with db.session_scope() as s:
        facets = {(row.field, row.value) for row in s.query(CatalogFacetValue).all()}
    assert facets >= {("technology", "python"), ("technology", "django")}


def test_projection_records_wikimedia_user_javascript_as_source_code_without_overwriting_declared_repository():
    wiki_source = "https://en.wikipedia.org/wiki/User:Enterprisey/tool.js"
    declared_repository = "https://github.com/example/tool"
    with db.session_scope() as s:
        s.add(_canonical("wiki-script", url=wiki_source))
        s.add(_canonical("wiki-script-with-repository", url=wiki_source, repository=declared_repository))
        s.add(_canonical("untrusted-script", url="https://example.org/wiki/User:Enterprisey/tool.js"))

    summary = catalog_projection.refresh_tool_names(["wiki-script", "wiki-script-with-repository", "untrusted-script"])

    assert summary == {"requested": 3, "refreshed": 3, "changed": 3, "errors": 0}
    inferred = catalog_projection.projection_payload("wiki-script")
    assert inferred["record"]["repository"] == wiki_source
    assert inferred["provenance"]["repository"] == [
        {
            "value": wiki_source,
            "source": catalog_projection.SOURCE_WIKIMEDIA_USER_SCRIPT,
            "sourceUrl": wiki_source,
            "observedAt": inferred["provenance"]["repository"][0]["observedAt"],
            "confidence": 95,
            "effective": True,
            "valid": True,
            "state": "syntax_valid",
        }
    ]
    declared = catalog_projection.projection_payload("wiki-script-with-repository")
    assert declared["record"]["repository"] == declared_repository
    assert [row["source"] for row in declared["provenance"]["repository"]] == [
        catalog_projection.SOURCE_CANONICAL,
        catalog_projection.SOURCE_WIKIMEDIA_USER_SCRIPT,
    ]
    assert [row["effective"] for row in declared["provenance"]["repository"]] == [True, False]
    assert "repository" not in catalog_projection.projection_payload("untrusted-script")["record"]


def test_approved_curation_is_only_source_that_replaces_valid_canonical_scalar():
    now = utcnow()
    with db.session_scope() as s:
        s.add(_canonical("alpha", url="https://official.example"))
        user = User(wm_sub="reviewer", username="Reviewer")
        s.add(user)
        s.flush()
        s.add(
            CatalogCuration(
                tool_name="alpha",
                created_by_user_id=user.id,
                reviewed_by_user_id=user.id,
                patch={"url": "https://corrected.example"},
                rationale="Official URL is obsolete.",
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    catalog_projection.refresh_tool_names(["alpha"])

    payload = catalog_projection.projection_payload("alpha")
    assert payload["record"]["url"] == "https://corrected.example"
    evidence = payload["provenance"]["url"]
    assert [item["source"] for item in evidence] == ["official_toolhub", "evolved_curation"]
    assert [item["effective"] for item in evidence] == [False, True]


def _approved_owner_curation(session, name, source_url, now, patch, base_source_values):
    user = User(wm_sub=f"owner-{name}", username="Alice")
    session.add(user)
    session.flush()
    row = CatalogCuration(
        tool_name=name,
        created_by_user_id=user.id,
        reviewed_by_user_id=user.id,
        patch=patch,
        edit_kind="wiki_userscript_owner",
        owner_proof={
            "wiki": "en.wikipedia.org",
            "username": "Alice",
            "sourceUrl": source_url,
            "proofMethod": "verified_person_binding_and_centralauth_id",
            "verifiedAt": now.isoformat() + "Z",
        },
        base_values=dict(base_source_values),
        base_source_values=dict(base_source_values),
        rationale="Owner verified the listing metadata.",
        review_status=REVIEW_APPROVED,
        created_at=now,
        modified_at=now,
        reviewed_at=now,
    )
    session.add(row)
    session.flush()
    return row.id


def test_approved_owner_overlay_survives_census_refresh_with_verified_provenance():
    now = utcnow()
    name = "wiki-script"
    source_url = "https://en.wikipedia.org/wiki/User:Alice/tool.js"
    with db.session_scope() as s:
        canonical = _canonical(
            name,
            title="Census title",
            description="Census description",
            url=source_url,
            keywords=["census"],
        )
        canonical.source = SOURCE_WIKI_USERSCRIPT
        canonical.source_url = source_url
        s.add(canonical)
        curation_id = _approved_owner_curation(
            s,
            name,
            source_url,
            now,
            {"title": "Owner title", "keywords": ["owner keyword"]},
            {"title": "Census title", "keywords": ["census"]},
        )

    catalog_projection.refresh_tool_names([name])

    initial = catalog_projection.projection_payload(name)
    assert initial["record"]["title"] == "Owner title"
    owner_evidence = next(
        item for item in initial["provenance"]["title"] if item["source"] == "verified_wiki_user_script_owner"
    )
    assert owner_evidence["revisionId"] == curation_id
    assert owner_evidence["ownerProof"]["username"] == "Alice"
    assert owner_evidence["ownerProof"]["sourceUrl"] == source_url

    with db.session_scope() as s:
        canonical = s.get(CanonicalToolCache, name)
        canonical.record = {**canonical.record, "description": "Refreshed census description"}

    catalog_projection.refresh_tool_names([name])

    refreshed = catalog_projection.projection_payload(name)
    assert refreshed["record"]["title"] == "Owner title"
    assert refreshed["record"]["description"] == "Refreshed census description"
    with db.session_scope() as s:
        canonical = s.get(CanonicalToolCache, name)
        assert canonical.record["title"] == "Census title"
        assert canonical.record["description"] == "Refreshed census description"


@pytest.mark.parametrize(
    ("field", "source_value", "clear_value"),
    [
        ("description", "Census description", ""),
        ("keywords", ["census keyword"], []),
        ("user_docs_url", [{"url": "https://example.org/docs", "language": "en"}], []),
    ],
)
def test_approved_owner_curation_can_clear_optional_metadata(field, source_value, clear_value):
    now = utcnow()
    name = "wiki-script-clear"
    source_url = "https://en.wikipedia.org/wiki/User:Alice/tool.js"
    with db.session_scope() as s:
        canonical = _canonical(name, url=source_url, **{field: source_value})
        canonical.source = SOURCE_WIKI_USERSCRIPT
        canonical.source_url = source_url
        s.add(canonical)
        _approved_owner_curation(s, name, source_url, now, {field: clear_value}, {field: source_value})

    catalog_projection.refresh_tool_names([name])

    projection = catalog_projection.projection_payload(name)
    assert projection["record"][field] == clear_value
    owner_evidence = next(
        item for item in projection["provenance"][field] if item["source"] == catalog_projection.SOURCE_OWNER_CURATION
    )
    assert owner_evidence["cleared"] is True
    assert owner_evidence["effective"] is True


def test_approved_owner_overlay_survives_userscript_directory_synchronization():
    wiki = "en.wikipedia.org"
    owner = "Alice"
    basename = "tool.js"
    title = f"User:{owner}/{basename}"
    name = userscript_toolinfo.tool_name(wiki, owner, basename)
    with db.session_scope() as s:
        s.add(
            UserScriptPage(
                wiki=wiki,
                title=title,
                owner=owner,
                basename=basename,
                content_model="javascript",
                docs_title="",
            )
        )
        s.add(
            UserScriptDirectoryEntry(
                wiki=wiki,
                title=title,
                owner=owner,
                basename=basename,
                tier="active",
                demand=1,
                position=1,
            )
        )

    initial_sync = userscript_toolinfo.synchronize(wiki)
    assert initial_sync["written"] == 1
    with db.session_scope() as s:
        canonical = s.get(CanonicalToolCache, name)
        source_title = canonical.record["title"]
        source_url = canonical.source_url
        curation_id = _approved_owner_curation(
            s,
            name,
            source_url,
            utcnow(),
            {"title": "Owner title"},
            {"title": source_title},
        )

    catalog_projection.refresh_tool_names([name])
    assert catalog_projection.projection_payload(name)["record"]["title"] == "Owner title"

    with db.session_scope() as s:
        page = s.execute(
            select(UserScriptPage).where(UserScriptPage.wiki == wiki, UserScriptPage.title == title)
        ).scalar_one()
        page.docs_title = "User:Alice/tool-documentation"

    refreshed_sync = userscript_toolinfo.synchronize(wiki)
    assert refreshed_sync["written"] == 1
    refreshed = catalog_projection.projection_payload(name)
    assert refreshed["record"]["title"] == "Owner title"
    assert refreshed["record"]["user_docs_url"] == ["https://en.wikipedia.org/wiki/User:Alice/tool-documentation"]
    evidence = next(
        item for item in refreshed["provenance"]["title"] if item["source"] == catalog_projection.SOURCE_OWNER_CURATION
    )
    assert evidence["revisionId"] == curation_id
    assert evidence["effective"] is True
    with db.session_scope() as s:
        canonical = s.get(CanonicalToolCache, name)
        assert canonical.record["title"] == source_title
        assert canonical.record["user_docs_url"] == "https://en.wikipedia.org/wiki/User:Alice/tool-documentation"


def test_owner_overlay_source_change_surfaces_conflict_without_overriding_census():
    now = utcnow()
    name = "wiki-script"
    source_url = "https://en.wikipedia.org/wiki/User:Alice/tool.js"
    with db.session_scope() as s:
        canonical = _canonical(name, title="Census title", url=source_url)
        canonical.source = SOURCE_WIKI_USERSCRIPT
        canonical.source_url = source_url
        s.add(canonical)
        _approved_owner_curation(s, name, source_url, now, {"title": "Owner title"}, {"title": "Census title"})

    with db.session_scope() as s:
        canonical = s.get(CanonicalToolCache, name)
        canonical.record = {**canonical.record, "title": "Changed by census"}

    catalog_projection.refresh_tool_names([name])

    payload = catalog_projection.projection_payload(name)
    assert payload["record"]["title"] == "Changed by census"
    owner_evidence = next(
        item for item in payload["provenance"]["title"] if item["source"] == "verified_wiki_user_script_owner"
    )
    assert owner_evidence["conflict"] is True
    assert owner_evidence["effective"] is False


def test_discovered_toolinfo_must_match_the_declared_tool_origin():
    with db.session_scope() as s:
        s.add(_canonical("alpha", technology_used=["Python"]))
        s.add(
            ToolinfoDiscovery(
                tool_name="alpha",
                tool_url="https://different.example",
                toolinfo_url="https://alpha.example/toolinfo.json",
                status="found",
                payload={"url": "https://different.example", "technology_used": ["Injected"]},
                checked_at=utcnow(),
            )
        )

    catalog_projection.refresh_tool_names(["alpha"])

    payload = catalog_projection.projection_payload("alpha")
    assert payload["record"]["technology_used"] == ["Python"]
    assert "self_hosted_toolinfo" not in payload["sourceTimestamps"]


@pytest.mark.parametrize("invalid_url", ["javascript:alert(1)", "https://[broken.example/path", "https://example.test:bad/path"])
def test_validate_curation_patch_bounds_fields_and_urls(invalid_url):
    patch, errors = catalog_projection.validate_curation_patch(
        {"name": "renamed", "url": invalid_url, "keywords": ["one", "one", "two"]}
    )

    assert patch == {"keywords": ["one", "two"]}
    assert {item["field"] for item in errors} == {"name", "url"}


def test_case_variant_curated_keywords_do_not_break_the_refresh_batch():
    """Facet rows are unique on the casefolded value; "OCR"/"ocr" must not collide."""
    patch, errors = catalog_projection.validate_curation_patch({"keywords": ["OCR", "ocr", "maps"]})
    assert patch == {"keywords": ["OCR", "maps"]} and errors == []

    now = utcnow()
    with db.session_scope() as s:
        s.add(_canonical("alpha"))
        user = User(wm_sub="reviewer", username="Reviewer")
        s.add(user)
        s.flush()
        s.add(
            CatalogCuration(
                tool_name="alpha",
                created_by_user_id=user.id,
                reviewed_by_user_id=user.id,
                # Bypasses validate_curation_patch on purpose: rows persisted
                # before that dedup existed still project through this path.
                patch={"keywords": ["OCR", "ocr"]},
                rationale="Case variants.",
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    summary = catalog_projection.refresh_tool_names(["alpha"])
    assert summary["errors"] == 0
    with db.session_scope() as s:
        rows = s.query(CatalogFacetValue).filter_by(tool_name="alpha", field="keywords").all()
    assert [(row.value, row.label) for row in rows] == [("ocr", "OCR")]


def test_candidate_repair_is_versioned_and_idempotent():
    with db.session_scope() as s:
        s.add(_canonical("alpha"))

    first = catalog_projection.refresh_candidates()
    second = catalog_projection.refresh_candidates()

    assert first["candidates"] == 1
    assert first["refreshed"] == 1
    assert second == {"candidates": 0, "requested": 0, "refreshed": 0, "changed": 0, "errors": 0}
    with db.session_scope() as s:
        assert s.get(CatalogToolProjection, "alpha").status == catalog_projection.STATUS_READY


def test_background_url_validation_survives_unchanged_projection_refresh(monkeypatch):
    with db.session_scope() as s:
        s.add(_canonical("alpha", url="https://alpha.example", repository="https://code.example/alpha"))
    catalog_projection.refresh_tool_names(["alpha"])
    monkeypatch.setattr(
        outbound,
        "probe_reachable",
        lambda _session, url, *, caller: outbound.ProbeResponse(url=url, status_code=200, content_type="text/html"),
    )

    summary = catalog_validation.refresh_candidates()
    catalog_projection.refresh_tool_names(["alpha"])

    work = {key: value for key, value in summary.items() if key not in {"spentSeconds", "budgeted"}}
    assert work == {"candidates": 2, "processed": 2, "recorded": 2, "reachable": 2, "errors": 0}
    payload = catalog_projection.projection_payload("alpha")
    assert payload["validation"]["url"]["reachable"] is True
    assert payload["validation"]["url"]["checkedValue"] == "https://alpha.example"


def test_analyzer_facets_dependency_row_emitted_with_preserved_label():
    """Analyzer dependencies should be emitted as facet rows."""
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("beta", technology_used=["Python"]))
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="beta",
                source_label="https://code.example/beta",
                report={
                    "dependencies": [
                        {
                            "value": "pypi:pywikibot",
                            "label": "PyWikiBot",
                            "confidence": 0.95,
                        }
                    ]
                },
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    catalog_projection.refresh_tool_names(["beta"])

    with db.session_scope() as s:
        facets = {
            (row.field, row.value, row.label, row.confidence_basis_points)
            for row in s.query(CatalogFacetValue).filter_by(tool_name="beta").all()
        }
    assert ("dependency", "pypi:pywikibot", "PyWikiBot", 9500) in facets


def test_analyzer_facets_wikimedia_api_row_emitted():
    """Analyzer APIs should be emitted as wikimedia_api facet rows."""
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("gamma"))
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="gamma",
                source_label="https://code.example/gamma",
                report={
                    "apis": [
                        {
                            "value": "wikidata-query-service",
                            "label": "Wikidata Query Service",
                            "confidence": 0.85,
                        }
                    ]
                },
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    catalog_projection.refresh_tool_names(["gamma"])

    with db.session_scope() as s:
        facets = {
            (row.field, row.value, row.label, row.confidence_basis_points)
            for row in s.query(CatalogFacetValue).filter_by(tool_name="gamma").all()
        }
    assert ("wikimedia_api", "wikidata-query-service", "Wikidata Query Service", 8500) in facets


def test_analyzer_facets_detected_technology_casefolded():
    """Analyzer technology should be casefolded, label preserved."""
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("delta"))
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="delta",
                source_label="https://code.example/delta",
                report={
                    "technology": [
                        {
                            "value": "Python",
                            "label": "Python",
                            "confidence": 0.92,
                        }
                    ]
                },
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    catalog_projection.refresh_tool_names(["delta"])

    with db.session_scope() as s:
        facets = {
            (row.field, row.value, row.label) for row in s.query(CatalogFacetValue).filter_by(tool_name="delta").all()
        }
    assert ("detected_technology", "python", "Python") in facets


def test_analyzer_facets_provenance_identifies_repository_analysis_and_report_id():
    """Analyzer facet provenance should identify the report."""
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("epsilon"))
        report = SourceAnalysisReport(
            user_id=user,
            tool_name="epsilon",
            source_label="https://code.example/epsilon",
            report={
                "dependencies": [
                    {
                        "value": "npm:lodash",
                        "label": "Lodash",
                        "confidence": 0.88,
                    }
                ]
            },
            review_status=REVIEW_APPROVED,
            reviewed_at=now,
        )
        s.add(report)
        s.flush()
        report_id = report.id

    catalog_projection.refresh_tool_names(["epsilon"])

    with db.session_scope() as s:
        row = s.query(CatalogFacetValue).filter_by(tool_name="epsilon", field="dependency").first()
    assert row is not None
    assert len(row.provenance) > 0
    assert any(item.get("source") == "repository_analysis" for item in row.provenance)
    assert any(item.get("reportId") == report_id for item in row.provenance)


def test_analyzer_facets_declared_facets_unchanged():
    """Declared facets should be present alongside analyzer facets."""
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("zeta", technology_used=["Java", "JavaScript"]))
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="zeta",
                source_label="https://code.example/zeta",
                report={
                    "technology": [
                        {
                            "value": "Go",
                            "label": "Go",
                            "confidence": 0.75,
                        }
                    ]
                },
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    catalog_projection.refresh_tool_names(["zeta"])

    with db.session_scope() as s:
        facets = s.query(CatalogFacetValue).filter_by(tool_name="zeta").all()
        fields = {(row.field, row.value) for row in facets}
    # Declared facets from technology_used should be present
    assert ("technology", "java") in fields
    assert ("technology", "javascript") in fields
    # Analyzer detected_technology facet should also be present
    assert ("detected_technology", "go") in fields


def test_analyzer_facets_no_report_projects_only_declared_facets():
    """Tool with no analysis report should have only declared facets, no analyzer facets."""
    with db.session_scope() as s:
        s.add(_canonical("iota", keywords=["search", "analysis"]))

    catalog_projection.refresh_tool_names(["iota"])

    with db.session_scope() as s:
        facets = [(row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="iota").all()]
    # Should have declared facets from keywords
    assert ("keywords", "search") in facets
    assert ("keywords", "analysis") in facets
    # Should NOT have analyzer facets since there was no report
    analyzer_facets = [f for f in facets if f[0] in {"dependency", "wikimedia_api", "detected_technology"}]
    assert not analyzer_facets, "Tools without reports should not have analyzer facets"


def test_analyzer_facets_reprojecting_twice_is_idempotent():
    """Reprojecting twice should produce identical rows, no duplicates.

    This ensures the delete-then-rebuild pattern in _replace_facets works
    correctly and doesn't create duplicates on re-projection.
    """
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("kappa"))
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="kappa",
                source_label="https://code.example/kappa",
                report={
                    "dependencies": [
                        {
                            "value": "cargo:serde",
                            "label": "Serde",
                            "confidence": 0.91,
                        }
                    ]
                },
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    catalog_projection.refresh_tool_names(["kappa"])
    first_facets = []
    with db.session_scope() as s:
        first_facets = sorted(
            [
                (row.field, row.value, row.label, row.confidence_basis_points)
                for row in s.query(CatalogFacetValue).filter_by(tool_name="kappa").all()
            ]
        )

    # Verify first run produced expected content
    assert len(first_facets) > 0, "First projection should produce facets"
    assert ("dependency", "cargo:serde", "Serde", 9100) in first_facets

    catalog_projection.refresh_tool_names(["kappa"])
    second_facets = []
    with db.session_scope() as s:
        second_facets = sorted(
            [
                (row.field, row.value, row.label, row.confidence_basis_points)
                for row in s.query(CatalogFacetValue).filter_by(tool_name="kappa").all()
            ]
        )

    # Second run should produce identical result
    assert first_facets == second_facets
    assert len(second_facets) == len(first_facets), "No duplicates should be created"


def test_analyzer_facets_malformed_report_does_not_error():
    """Malformed reports should not error or cost tool declared facets.

    Analyzer facets (dependency, wikimedia_api, detected_technology) should not
    appear when the report is malformed, but declared facets must survive.
    """
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("lambda", technology_used=["Ruby"]))
        # Report with various malformations
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="lambda",
                source_label="https://code.example/lambda",
                report={
                    "dependencies": "not a list",  # Should be skipped
                    "apis": ["not-a-dict"],  # List with non-dict entry
                    "technology": [
                        {"value": "", "label": "Empty"},  # Empty value
                        {"value": "Rust", "confidence": float("nan")},  # NaN confidence
                    ],
                },
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    # Should not raise, should still project declared facets
    catalog_projection.refresh_tool_names(["lambda"])

    with db.session_scope() as s:
        facets = [(row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="lambda").all()]
    # Declared facets should be present
    assert ("technology", "ruby") in facets
    # No analyzer facets should be produced from malformed report
    analyzer_rows = [f for f in facets if f[0] in {"dependency", "wikimedia_api", "detected_technology"}]
    assert not analyzer_rows


def test_analyzer_facets_dedupe_keeps_max_confidence():
    """Two findings with same value but different confidence should produce one row with max confidence."""
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("mu"))
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="mu",
                source_label="https://code.example/mu",
                report={
                    "dependencies": [
                        {
                            "value": "npm:express",
                            "label": "Express",
                            "confidence": 0.80,
                        },
                        {
                            "value": "npm:express",
                            "label": "Express.js",
                            "confidence": 0.95,
                        },
                        {
                            # A LOWER-confidence duplicate after the max: the
                            # existing entry must be kept, not overwritten.
                            "value": "npm:express",
                            "label": "express (weak)",
                            "confidence": 0.60,
                        },
                    ]
                },
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    catalog_projection.refresh_tool_names(["mu"])

    with db.session_scope() as s:
        rows = s.query(CatalogFacetValue).filter_by(tool_name="mu", field="dependency", value="npm:express").all()
    # Should have exactly one row with the max confidence
    assert len(rows) == 1
    assert rows[0].confidence_basis_points == 9500  # max of 0.80, 0.95, 0.60
    assert rows[0].label == "Express.js"  # the max-confidence finding's label


def test_graph_enrichment_refresh_produces_analyzer_facets():
    """Verify that graph_enrichment.refresh_tool_names triggers analyzer facet projection.

    This tests that when a SourceAnalysisReport exists with analyzer data,
    calling graph_enrichment.refresh_tool_names produces analyzer facets in
    catalog_facet_values. This is the integration point called by
    repository_scan.py:309 after storing a new report.
    """
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        # Create a canonical tool (as would exist from Toolhub)
        s.add(_canonical("omega"))
        # Create a SourceAnalysisReport (as would be created by repository_scan)
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="omega",
                source_label="https://code.example/omega",
                report={
                    "dependencies": [{"value": "npm:lodash", "label": "Lodash", "confidence": 0.87}],
                    "technology": [{"value": "JavaScript", "label": "JavaScript", "confidence": 0.95}],
                },
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    # Call graph_enrichment.refresh_tool_names as repository_scan.py would
    graph_enrichment.refresh_tool_names(["omega"])

    # Verify analyzer facets were produced in the catalog projection
    with db.session_scope() as s:
        facets = {(row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="omega").all()}

    # Should have analyzer facets from the report
    assert ("dependency", "npm:lodash") in facets
    assert ("detected_technology", "javascript") in facets


def test_analyzer_facets_containment_preserves_healthy_tool_in_batch(monkeypatch):
    """Malformed report in a batch must not cost healthy tools their declared facets.

    This exercises the savepoint containment in _emit_analyzer_facets: co-batch
    a poisoned tool with a healthy one and verify both behave correctly.

    The poison tool's _analyzer_facets is monkeypatched to return a DUPLICATE
    (field, value) pair (violating the unique constraint), forcing a flush-time
    SQLAlchemyError that the savepoint must contain.
    """
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        # Healthy tool with declared facets and analyzer findings
        s.add(_canonical("healthy", technology_used=["Python"]))
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="healthy",
                source_label="https://code.example/healthy",
                report={"dependencies": [{"value": "pypi:requests", "label": "requests", "confidence": 0.90}]},
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )
        # Poisoned tool - its report will be valid but we'll monkeypatch to make it fail
        s.add(_canonical("poison"))
        poison_report = SourceAnalysisReport(
            user_id=user,
            tool_name="poison",
            source_label="https://code.example/poison",
            report={
                "dependencies": [
                    {
                        "value": "pypi:bad",
                        "label": "bad",
                        "confidence": 0.50,
                    }
                ]
            },
            review_status=REVIEW_APPROVED,
            reviewed_at=now,
        )
        s.add(poison_report)
        s.flush()
        poison_report_id = poison_report.id

    # Patch the PURE EXTRACTOR, never _emit_analyzer_facets itself: the
    # savepoint under test lives inside _emit_analyzer_facets, so replacing
    # that function would exercise the test's own code instead of the
    # production containment (which is exactly how an earlier version of
    # this test passed while the savepoint was deleted).
    original_analyzer_facets = catalog_projection._analyzer_facets

    def poisoned_analyzer_facets(report):
        facets = original_analyzer_facets(report)
        # The poison tool's findings are returned twice, so production code
        # inserts two rows with the same (tool_name, field, value) and the
        # UniqueConstraint fails at FLUSH time — the failure mode the
        # savepoint exists to contain.
        if any(value == "pypi:bad" for _, value, _, _ in facets):
            return facets + facets
        return facets

    monkeypatch.setattr(catalog_projection, "_analyzer_facets", poisoned_analyzer_facets)

    # Refresh both tools in the same batch
    summary = catalog_projection.refresh_tool_names(["healthy", "poison"])
    # Both should be refreshed without batch-level errors
    assert summary["refreshed"] == 2
    assert summary["errors"] == 0

    with db.session_scope() as s:
        # Healthy tool must keep its declared facets, status, and analyzer facets
        healthy_proj = s.get(CatalogToolProjection, "healthy")
        assert healthy_proj.status == STATUS_READY
        healthy_facets = {
            (row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="healthy").all()
        }
        assert ("technology", "python") in healthy_facets
        # Healthy tool should have analyzer facets from its good report
        assert ("dependency", "pypi:requests") in healthy_facets

        # Poison tool should also have status ready, declared facets intact, but no analyzer facets
        # (the savepoint rolled back the analyzer emission, keeping only declared facets)
        poison_proj = s.get(CatalogToolProjection, "poison")
        assert poison_proj.status == STATUS_READY
        poison_facets = {
            (row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="poison").all()
        }
        # Check: no analyzer facets for poison (the savepoint caught the error)
        analyzer_facets = {f for f in poison_facets if f[0] in {"dependency", "wikimedia_api", "detected_technology"}}
        assert not analyzer_facets, f"Expected no analyzer facets, got {analyzer_facets}"


def test_refresh_candidates_includes_tools_with_newer_reports():
    """Verify candidate selection includes tools with newer analysis reports.

    A tool that is status=ready, at current version, but whose latest
    SourceAnalysisReport is newer than its projection's refreshed_at
    should be a candidate for re-projection (C3 fix).
    """
    now = utcnow()
    older_time = now - timedelta(hours=1)
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("outdated"))

    # First projection at older_time
    catalog_projection.refresh_tool_names(["outdated"])

    # Manually update the projection's refreshed_at to simulate older projection
    with db.session_scope() as s:
        proj = s.get(CatalogToolProjection, "outdated")
        proj.refreshed_at = older_time
        s.flush()

    # Add a new report at current time (newer than the projection)
    with db.session_scope() as s:
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="outdated",
                source_label="https://code.example/outdated",
                report={"dependencies": [{"value": "npm:axios", "label": "axios", "confidence": 0.88}]},
                review_status=REVIEW_APPROVED,
                reviewed_at=now,  # Newer than projection's refreshed_at
            )
        )

    # refresh_candidates should pick up this tool because report is newer
    candidates = catalog_projection.refresh_candidates()
    assert candidates["candidates"] >= 1, "Tool with newer report should be a candidate"
    assert candidates["refreshed"] >= 1, "Tool should be refreshed"

    # Verify the new analyzer facet was projected
    with db.session_scope() as s:
        facets = {(row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="outdated").all()}
    assert ("dependency", "npm:axios") in facets, "Analyzer facet should be present after re-projection"


def test_refresh_candidates_purges_facets_after_report_rejection():
    """Rejecting the only approved report must stop its facets being served.

    After moderation flips the report away from approved, the tool no longer
    appears in the approved-report timestamp map, so the newer-report branch
    can never fire — the analyzer-facets-without-approved-report branch must
    catch it instead.
    """
    now = utcnow()
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        s.add(_canonical("moderated"))
        s.add(
            SourceAnalysisReport(
                user_id=user_obj.id,
                tool_name="moderated",
                source_label="https://code.example/moderated",
                report={"dependencies": [{"value": "npm:leftpad", "label": "leftpad", "confidence": 0.9}]},
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    catalog_projection.refresh_tool_names(["moderated"])
    with db.session_scope() as s:
        facets = {row.field for row in s.query(CatalogFacetValue).filter_by(tool_name="moderated").all()}
        assert "dependency" in facets, "Approved report should project analyzer facets"
        report = s.query(SourceAnalysisReport).filter_by(tool_name="moderated").one()
        report.review_status = "rejected"
        report.reviewed_at = utcnow()

    result = catalog_projection.refresh_candidates()
    assert result["refreshed"] >= 1, "Tool with rejected report should be re-projected"
    with db.session_scope() as s:
        facets = {row.field for row in s.query(CatalogFacetValue).filter_by(tool_name="moderated").all()}
    assert "dependency" not in facets, "Rejected report's facets must be purged"

    # And the purge converges: a second sweep finds nothing left to redo.
    assert catalog_projection.refresh_candidates()["candidates"] == 0


def test_refresh_candidates_uses_max_report_timestamp_with_multiple_reports():
    """Verify that with multiple reports per tool, only the newest determines candidacy.

    When a tool has multiple SourceAnalysisReports, the aggregate query should
    pick the max(coalesce(reviewed_at, created_at)) and compare that to refreshed_at.
    An older report should not trigger candidacy if a newer report is not newer than
    the projection.
    """
    now = utcnow()
    older_time = now - timedelta(hours=2)
    mid_time = now - timedelta(hours=1)
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("multiversion"))

    # First projection at mid_time
    catalog_projection.refresh_tool_names(["multiversion"])

    # Manually update the projection's refreshed_at
    with db.session_scope() as s:
        proj = s.get(CatalogToolProjection, "multiversion")
        proj.refreshed_at = mid_time
        s.flush()

    # Add multiple reports: older one and then a newer one
    with db.session_scope() as s:
        # Older report (should not cause candidacy)
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="multiversion",
                source_label="https://code.example/multiversion",
                report={"dependencies": []},
                review_status=REVIEW_APPROVED,
                reviewed_at=older_time,
            )
        )
        # Newer report (should cause candidacy because it's newer than refreshed_at)
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="multiversion",
                source_label="https://code.example/multiversion",
                report={"dependencies": [{"value": "npm:lodash", "label": "lodash", "confidence": 0.95}]},
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    # refresh_candidates should pick up this tool because the MAX report (now) is newer
    candidates = catalog_projection.refresh_candidates()
    assert candidates["candidates"] >= 1, "Tool with newer report should be a candidate"
    assert candidates["refreshed"] >= 1, "Tool should be refreshed"

    # Verify the new analyzer facet was projected (from the newest report)
    with db.session_scope() as s:
        facets = {
            (row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="multiversion").all()
        }
    assert ("dependency", "npm:lodash") in facets, "Analyzer facet from newest report should be present"


def test_refresh_candidates_uses_created_at_when_reviewed_at_is_none():
    """Verify that coalesce(reviewed_at, created_at) works in the aggregate.

    When a report has reviewed_at=None, the created_at should be used for comparison.
    """
    now = utcnow()
    older_time = now - timedelta(hours=1)
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("unreviewed"))

    # First projection at older_time
    catalog_projection.refresh_tool_names(["unreviewed"])

    # Manually update the projection's refreshed_at
    with db.session_scope() as s:
        proj = s.get(CatalogToolProjection, "unreviewed")
        proj.refreshed_at = older_time
        s.flush()

    # Add a report with reviewed_at=None but created_at newer than refreshed_at
    with db.session_scope() as s:
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="unreviewed",
                source_label="https://code.example/unreviewed",
                report={"dependencies": [{"value": "npm:uuid", "label": "uuid", "confidence": 0.90}]},
                review_status=REVIEW_APPROVED,
                created_at=now,  # Newer than projection's refreshed_at
                reviewed_at=None,  # Not reviewed yet
            )
        )

    # refresh_candidates should pick up this tool because created_at is newer
    candidates = catalog_projection.refresh_candidates()
    assert candidates["candidates"] >= 1, "Tool with newer created_at should be a candidate"
    assert candidates["refreshed"] >= 1, "Tool should be refreshed"

    # Verify the analyzer facet was projected
    with db.session_scope() as s:
        facets = {(row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="unreviewed").all()}
    assert ("dependency", "npm:uuid") in facets, "Analyzer facet should be present after re-projection"


def test_refresh_candidates_excludes_tools_with_older_reports():
    """Verify that tools with reports older than refreshed_at are NOT candidates.

    This proves that the comparison works correctly: a tool with old reports
    should not trigger re-projection.
    """
    now = utcnow()
    newer_time = now + timedelta(hours=1)
    old_report_time = now - timedelta(hours=2)
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("oldreport"))

    # First projection at newer_time (future, to simulate old report)
    catalog_projection.refresh_tool_names(["oldreport"])

    # Manually update the projection's refreshed_at to a future time
    with db.session_scope() as s:
        proj = s.get(CatalogToolProjection, "oldreport")
        proj.refreshed_at = newer_time
        s.flush()

    # Add a report with old timestamp (older than refreshed_at)
    with db.session_scope() as s:
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="oldreport",
                source_label="https://code.example/oldreport",
                report={"dependencies": []},
                review_status=REVIEW_APPROVED,
                reviewed_at=old_report_time,
            )
        )

    # refresh_candidates should NOT include this tool
    candidates = catalog_projection.refresh_candidates()
    # The tool is already at current version and has no retry backoff,
    # so it shouldn't be in candidates (or only from backoff logic, not report comparison)
    with db.session_scope() as s:
        proj = s.get(CatalogToolProjection, "oldreport")
        # Verify refreshed_at is still the newer time and next_attempt_at is None (no backoff)
        assert proj.refreshed_at == newer_time
        assert proj.next_attempt_at is None

    # The tool should not have been re-projected due to the old report
    # (We can infer this because if it were a candidate, it would have been refreshed)


def test_analyzer_facets_report_not_dict_coverage():
    """Test that a non-dict report is skipped without error.

    This covers the guard at catalog_projection._analyzer_facets:399-400.
    """
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("notdict", technology_used=["Python"]))
        # Report is a list, not a dict
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="notdict",
                source_label="https://code.example/notdict",
                report=["not", "a", "dict"],  # This is not a dict
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    # Should not raise
    catalog_projection.refresh_tool_names(["notdict"])

    with db.session_scope() as s:
        facets = [(row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="notdict").all()]
    # Declared facets should survive
    assert ("technology", "python") in facets
    # No analyzer facets from the non-dict report
    analyzer_rows = [f for f in facets if f[0] in {"dependency", "wikimedia_api", "detected_technology"}]
    assert not analyzer_rows


def test_analyzer_facets_non_numeric_confidence_dropped():
    """Findings without a usable confidence are dropped, not kept at 0.

    tool_facets.py documents analyzer confidence as detection certainty and
    promises missing values drop the finding entirely.
    """
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("badconf", technology_used=["Python"]))
        # Report with various bad confidence values
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="badconf",
                source_label="https://code.example/badconf",
                report={
                    "dependencies": [
                        {"value": "pypi:good", "label": "good", "confidence": 0.95},
                        {"value": "pypi:string", "label": "string conf", "confidence": "not-a-number"},
                        {"value": "pypi:none", "label": "none conf", "confidence": None},
                    ]
                },
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    # Should not raise
    catalog_projection.refresh_tool_names(["badconf"])

    with db.session_scope() as s:
        facets = {
            (row.field, row.value, row.confidence_basis_points)
            for row in s.query(CatalogFacetValue).filter_by(tool_name="badconf").all()
        }
    # Good facet should be present with correct confidence
    assert ("dependency", "pypi:good", 9500) in facets
    # Findings without a usable confidence never become facet rows
    values = {value for _, value, _ in facets}
    assert "pypi:string" not in values
    assert "pypi:none" not in values


def test_latest_report_times_respects_review_approved_filter():
    """Test that _latest_report_times only includes REVIEW_APPROVED reports.

    This covers the where clause at catalog_projection._latest_report_times:231.
    """
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("filtered"))
        # Add a non-approved report (should be ignored)
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="filtered",
                source_label="https://code.example/filtered",
                report={"dependencies": []},
                review_status="pending",  # Not approved
                created_at=now,
            )
        )
        # Add an approved report (should be included)
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="filtered",
                source_label="https://code.example/filtered",
                report={"dependencies": []},
                review_status=REVIEW_APPROVED,
                reviewed_at=now - timedelta(hours=1),  # Older but approved
            )
        )

    with db.session_scope() as s:
        times = catalog_projection._latest_report_times(s)

    # Should include only the approved report, not the newer pending one
    assert "filtered" in times
    # The timestamp should be from the approved report
    assert times["filtered"] == now - timedelta(hours=1)


def test_refresh_candidates_clamps_future_dated_reports():
    """Test that future-dated reports don't make tools perpetual candidates.

    This covers the report_timestamp <= now check at
    catalog_projection.refresh_candidates:640-641.
    """
    now = utcnow()
    future_time = now + timedelta(hours=1)
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("future"))

    # First projection
    catalog_projection.refresh_tool_names(["future"])

    # Add a future-dated report
    with db.session_scope() as s:
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="future",
                source_label="https://code.example/future",
                report={"dependencies": []},
                review_status=REVIEW_APPROVED,
                reviewed_at=future_time,  # In the future!
            )
        )

    # refresh_candidates should NOT include this tool because report_timestamp > now
    result = catalog_projection.refresh_candidates()
    # The tool is already at current version, so should not be a candidate
    # (The future report doesn't make it a candidate because of the <= now clamp)
    # result["refreshed"] should be 0 because future tool was not refreshed
    assert result["refreshed"] == 0


def test_projection_version_bump_forces_refresh_and_analyzer_facets():
    """Verify C-2 fix: version bump causes re-projection with analyzer facets.

    When PROJECTION_VERSION is bumped, tools at the old version become candidates
    for re-projection. After refresh, a tool with an analyzer report should gain
    analyzer facets. This is the phase 1 headline deliverable.
    """
    now = utcnow()
    user = None
    with db.session_scope() as s:
        user_obj = User(wm_sub="scanner", username="Scanner")
        s.add(user_obj)
        s.flush()
        user = user_obj.id
        s.add(_canonical("versiontest", technology_used=["Python"]))
        # Add a report with analyzer findings
        s.add(
            SourceAnalysisReport(
                user_id=user,
                tool_name="versiontest",
                source_label="https://code.example/versiontest",
                report={
                    "dependencies": [{"value": "pypi:requests", "label": "requests", "confidence": 0.92}],
                    "technology": [{"value": "Python", "label": "Python", "confidence": 0.99}],
                },
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    # First projection at current version
    catalog_projection.refresh_tool_names(["versiontest"])

    with db.session_scope() as s:
        proj = s.get(CatalogToolProjection, "versiontest")
        # Verify initial projection has analyzer facets
        facets_before = {
            (row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="versiontest").all()
        }
        assert ("dependency", "pypi:requests") in facets_before
        assert ("detected_technology", "python") in facets_before
        # Manually downgrade the projection version to simulate old schema
        old_version = proj.projection_version
        proj.projection_version = old_version - 1

    # Now refresh_candidates should include the tool due to version mismatch
    result = catalog_projection.refresh_candidates()
    assert result["refreshed"] >= 1

    # After refresh, analyzer facets should still be present
    with db.session_scope() as s:
        proj = s.get(CatalogToolProjection, "versiontest")
        assert proj.projection_version == catalog_projection.PROJECTION_VERSION
        facets_after = {
            (row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="versiontest").all()
        }
        # Critical: analyzer facets must persist through version bump
        assert ("dependency", "pypi:requests") in facets_after
        assert ("detected_technology", "python") in facets_after
        assert ("technology", "python") in facets_after  # Declared facet also present


def test_localized_title_dict_prefers_en_or_mul_then_falls_back_to_any_value():
    with db.session_scope() as s:
        s.add(_canonical("alpha", title={"mul": "Universal Title"}))
        s.add(_canonical("beta", title={"xx": "", "yy": "Yet another title"}))

    catalog_projection.refresh_tool_names(["alpha", "beta"])

    with db.session_scope() as s:
        alpha_search_text = s.get(CatalogToolProjection, "alpha").search_text
        beta_search_text = s.get(CatalogToolProjection, "beta").search_text
    assert "universal title" in alpha_search_text
    assert "yet another title" in beta_search_text


def test_url_validation_flags_empty_and_credentialed_urls():
    empty_patch, empty_errors = catalog_projection.validate_curation_patch({"url": ""})
    assert empty_patch == {"url": ""}
    assert empty_errors == []

    creds_patch, creds_errors = catalog_projection.validate_curation_patch({"url": "https://user:pass@host.example/"})
    assert creds_patch == {}
    assert creds_errors == [{"field": "url", "message": "Credentials are not allowed in public URLs."}]


def test_validate_curation_patch_rejects_non_dict_non_list_and_empty_input():
    patch, errors = catalog_projection.validate_curation_patch("not-a-dict")
    assert patch == {}
    assert errors == [{"field": "patch", "message": "patch must be an object"}]

    list_patch, list_errors = catalog_projection.validate_curation_patch({"keywords": "not-a-list"})
    assert list_patch == {}
    assert list_errors == [{"field": "keywords", "message": "value must be a list"}]

    empty_patch, empty_errors = catalog_projection.validate_curation_patch({})
    assert empty_patch == {}
    assert empty_errors == [{"field": "patch", "message": "patch must contain at least one supported field"}]


def test_validate_curation_patch_accepts_scalar_non_url_fields():
    patch, errors = catalog_projection.validate_curation_patch({"title": "  New   Title  "})
    assert patch == {"title": "New Title"}
    assert errors == []


def test_same_origin_toolinfo_requires_both_urls():
    assert catalog_projection._same_origin_toolinfo("", "https://alpha.example/toolinfo.json") is False  # noqa: SLF001
    assert catalog_projection._same_origin_toolinfo("https://alpha.example", "") is False  # noqa: SLF001


def test_latest_reports_skips_rows_with_blank_tool_name():
    now = utcnow()
    with db.session_scope() as s:
        user = User(wm_sub="reviewer", username="Reviewer")
        s.add(user)
        s.flush()
        s.add(
            SourceAnalysisReport(
                user_id=user.id,
                tool_name="",
                report={"suggestions": {"toolinfoPatch": {"title": "Blank name"}}},
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )
        s.add(
            SourceAnalysisReport(
                user_id=user.id,
                tool_name="alpha",
                report={"suggestions": {"toolinfoPatch": {"title": "Alpha report"}}},
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    with db.session_scope() as s:
        reports = catalog_projection._latest_reports(s, ["", "alpha"])  # noqa: SLF001

    assert set(reports) == {"alpha"}


def test_sources_by_tool_skips_non_dict_evidence_payloads():
    now = utcnow()
    with db.session_scope() as s:
        user = User(wm_sub="reviewer", username="Reviewer")
        s.add(user)
        s.flush()
        # A canonical row whose record is present but not a dict (defensive malformed data).
        s.add(
            CanonicalToolCache(
                tool_name="alpha",
                record="",
                source_url="https://toolhub.wikimedia.org/api/tools/alpha/",
                fetched_at=now,
                expires_at=now,
                stale_until=now,
            )
        )

        source = ToolinfoSource(url="https://alpha.example/toolinfo.json", valid=True, last_fetched_at=now)
        s.add(source)
        s.flush()
        s.add(
            ToolinfoSourceItem(
                tool_name="alpha",
                source_id=source.id,
                source_url=source.url,
                payload=None,
                last_seen_at=now,
            )
        )
        s.add(
            CatalogCuration(
                tool_name="alpha",
                created_by_user_id=user.id,
                reviewed_by_user_id=user.id,
                patch=["not", "a", "dict"],
                rationale="Malformed curation payload.",
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    with db.session_scope() as s:
        sources = catalog_projection._sources_by_tool(s, ["alpha"])  # noqa: SLF001

    assert sources.get("alpha", []) == []


def test_discovery_without_a_checked_at_timestamp_is_not_recorded_as_observed():
    with db.session_scope() as s:
        s.add(_canonical("alpha"))
        s.add(
            ToolinfoDiscovery(
                tool_name="alpha",
                tool_url="https://alpha.example",
                toolinfo_url="https://alpha.example/toolinfo.json",
                status="found",
                payload={"technology_used": ["Rust"]},
                checked_at=None,
            )
        )

    catalog_projection.refresh_tool_names(["alpha"])

    payload = catalog_projection.projection_payload("alpha")
    assert payload["record"]["technology_used"] == ["Rust"]
    assert "self_hosted_toolinfo" not in payload["sourceTimestamps"]


def test_invalid_curation_url_without_other_evidence_leaves_field_unset():
    now = utcnow()
    with db.session_scope() as s:
        s.add(_canonical("alpha"))
        user = User(wm_sub="reviewer", username="Reviewer")
        s.add(user)
        s.flush()
        s.add(
            CatalogCuration(
                tool_name="alpha",
                created_by_user_id=user.id,
                reviewed_by_user_id=user.id,
                patch={"url": "javascript:alert(1)"},
                rationale="Bad correction.",
                review_status=REVIEW_APPROVED,
                reviewed_at=now,
            )
        )

    catalog_projection.refresh_tool_names(["alpha"])

    payload = catalog_projection.projection_payload("alpha")
    assert "url" not in payload["record"]
    assert payload["validation"]["url"]["state"] == "missing"
    evidence = payload["provenance"]["url"]
    assert [item["source"] for item in evidence] == ["evolved_curation"]
    assert evidence[0]["valid"] is False


def test_mark_failures_records_error_and_backoff_then_swallows_session_errors(monkeypatch):
    catalog_projection._mark_failures(["alpha"], ValueError("boom"))  # noqa: SLF001

    with db.session_scope() as s:
        row = s.get(CatalogToolProjection, "alpha")
        assert row.status == catalog_projection.STATUS_ERROR
        assert row.attempts == 1
        assert row.last_error == "boom"
        assert row.next_attempt_at is not None
        assert row.next_attempt_at > utcnow()

    catalog_projection._mark_failures(["alpha"], ValueError("boom again"))  # noqa: SLF001
    with db.session_scope() as s:
        assert s.get(CatalogToolProjection, "alpha").attempts == 2

    @contextlib.contextmanager
    def _raise_session_scope():
        raise SQLAlchemyError("session boom")
        yield  # pragma: no cover - unreachable, contextmanager requires a yield

    monkeypatch.setattr(catalog_projection.db, "session_scope", _raise_session_scope)

    catalog_projection._mark_failures(["alpha"], ValueError("swallowed"))  # noqa: SLF001 - must not raise


def test_refresh_batch_marks_failures_when_assembly_raises(monkeypatch):
    with db.session_scope() as s:
        s.add(_canonical("alpha"))

    def _boom(_s, _names):
        msg = "boom"
        raise ValueError(msg)

    monkeypatch.setattr(catalog_projection, "_sources_by_tool", _boom)

    summary = catalog_projection.refresh_tool_names(["alpha"])

    assert summary == {"requested": 1, "refreshed": 0, "changed": 0, "errors": 1}
    with db.session_scope() as s:
        row = s.get(CatalogToolProjection, "alpha")
        assert row.status == catalog_projection.STATUS_ERROR
        assert "boom" in row.last_error


def test_refresh_batch_with_no_names_returns_zero_summary():
    assert catalog_projection._refresh_batch([]) == {  # noqa: SLF001
        "requested": 0,
        "refreshed": 0,
        "changed": 0,
        "errors": 0,
    }


def test_refresh_candidates_skips_tools_pending_backoff():
    with db.session_scope() as s:
        s.add(_canonical("alpha"))

    catalog_projection._mark_failures(["alpha"], ValueError("boom"))  # noqa: SLF001

    result = catalog_projection.refresh_candidates()

    assert result["candidates"] == 0
    assert result["refreshed"] == 0


def test_projection_payload_returns_none_for_a_blank_name():
    assert catalog_projection.projection_payload("") is None
    assert catalog_projection.projection_payload("   ") is None


def test_localized_text_falls_back_to_the_whole_value_when_every_candidate_is_blank():
    value = {"fr": "   "}
    assert catalog_projection._localized_text(value) == catalog_projection._clean_text(value)


def test_replace_facets_skips_a_value_whose_label_cleans_to_empty(monkeypatch):
    real_clean = catalog_projection._clean_text
    calls = {"n": 0}

    def flaky_clean(value):
        if value == "trigger":
            calls["n"] += 1
            return "kept" if calls["n"] == 1 else ""
        return real_clean(value)

    monkeypatch.setattr(catalog_projection, "_clean_text", flaky_clean)

    class RecordingSession:
        def __init__(self):
            self.added = []

        def execute(self, statement):
            return None

        def add(self, row):
            self.added.append(row)

    s = RecordingSession()
    catalog_projection._replace_facets(s, "gap-tool", {"keywords": ["trigger"]}, {}, utcnow())
    # The value passed _values' cleanliness filter but its label cleaned to
    # empty on the second pass, so no facet row may be recorded for it.
    assert calls["n"] == 2
    assert s.added == []


def test_purpose_annotations_project_as_task_and_audience_facets():
    with db.session_scope() as s:
        s.add(
            _canonical(
                "annotated",
                annotations={"tasks": ["analysis"], "audiences": ["researchers"]},
            )
        )

    catalog_projection.refresh_tool_names(["annotated"])

    payload = catalog_projection.projection_payload("annotated")
    assert payload["record"]["tasks"] == ["analysis"]
    assert payload["record"]["audiences"] == ["researchers"]
    with db.session_scope() as s:
        facets = {(row.field, row.value) for row in s.query(CatalogFacetValue).filter_by(tool_name="annotated")}
    assert facets >= {("tasks", "analysis"), ("audiences", "researchers")}


def test_annotation_fallback_uses_annotations_when_core_fields_are_empty():
    with db.session_scope() as s:
        s.add(
            _canonical(
                "narrow",
                annotations={"tasks": ["analysis"], "tool_type": "bot", "for_wikis": ["commons.wikimedia.org"]},
            )
        )

    catalog_projection.refresh_tool_names(["narrow"])

    payload = catalog_projection.projection_payload("narrow")
    assert payload["record"]["tasks"] == ["analysis"]
    assert payload["record"]["tool_type"] == "bot"
    assert payload["record"]["for_wikis"] == ["commons.wikimedia.org"]
    with db.session_scope() as s:
        fields = {row.field for row in s.query(CatalogFacetValue).filter_by(tool_name="narrow")}
    assert fields >= {"tasks", "tool_type", "wiki"}


def test_projection_preserves_annotation_metadata_and_localized_urls():
    with db.session_scope() as s:
        s.add(
            _canonical(
                "metadata",
                annotations={
                    "api_url": "https://example.org/api",
                    "for_wikis": ["www.wikidata.org"],
                    "content_types": ["data::structured"],
                    "subject_domains": ["science"],
                    "tasks": ["analysis"],
                    "wikidata_qid": "Q42",
                    "user_docs_url": [{"language": "fr", "url": "https://docs.example/fr"}],
                },
            )
        )

    catalog_projection.refresh_tool_names(["metadata"])

    payload = catalog_projection.projection_payload("metadata")
    record = payload["record"]
    assert record["api_url"] == "https://example.org/api"
    assert record["for_wikis"] == ["www.wikidata.org"]
    assert record["content_types"] == ["data::structured"]
    assert record["subject_domains"] == ["science"]
    assert record["tasks"] == ["analysis"]
    assert record["wikidata_qid"] == "Q42"
    assert record["user_docs_url"] == [{"language": "fr", "url": "https://docs.example/fr"}]
    user_docs = payload["provenance"]["user_docs_url"]
    assert user_docs[0]["value"] == {"language": "fr", "url": "https://docs.example/fr"}
    assert user_docs[0]["valid"] is True
    assert user_docs[0]["effective"] is True


def test_annotation_metadata_does_not_override_a_populated_core_value():
    with db.session_scope() as s:
        s.add(
            _canonical(
                "core-wins",
                tool_type="web app",
                for_wikis=["en.wikipedia.org"],
                annotations={"tool_type": "bot", "for_wikis": ["commons.wikimedia.org"]},
            )
        )

    catalog_projection.refresh_tool_names(["core-wins"])

    record = catalog_projection.projection_payload("core-wins")["record"]
    assert record["tool_type"] == "web app"
    assert record["for_wikis"] == ["en.wikipedia.org"]


# --- display labels ----------------------------------------------------------

VIEWS = ROOT / "public_html" / "views"


@pytest.mark.parametrize(
    ("view", "marker"),
    [("tool.js", "CATALOG_SOURCE_LABELS = {"), ("toolforms.js", "const sourceLabels = {")],
)
def test_every_projection_source_has_a_display_label(view, marker):
    """A source the frontend cannot name is rendered as its raw key.

    Both maps fall back to `row.source`, so a source added here without a label
    there does not fail anything -- it just puts `wikimedia_user_script` on a
    tool page in front of a reader. That is how two sources reached production
    unlabelled, and neither map is reachable from Python except by reading it.
    """
    text = (VIEWS / view).read_text(encoding="utf-8")
    start = text.index(marker)
    block = text[start : text.index("};", start)]
    missing = sorted(source for source in catalog_projection.SOURCE_CONFIDENCE if f"{source}:" not in block)

    assert not missing, f"{view} has no label for: {', '.join(missing)}"


def _selects_from(statements, table, column):
    """Statements that read one column of one table, however SQLAlchemy quoted it."""
    return [
        text
        for text in statements
        if table in text.lower() and column in text.lower() and text.lstrip().upper().startswith("SELECT")
    ]


def test_the_candidate_scan_never_reads_the_projection_payload_columns():
    """The scan decides from scheduling columns, so it must not drag payloads along.

    `refresh_candidates` needs five scalars per row -- name, version, status and
    the two timestamps -- to decide who is due. A projection row also carries
    four JSON blobs and `search_text`, averaging ~10KB in production across
    28,000 rows. Selecting the entity loaded every byte of that to read five
    fields, which is what OOM-killed the deploy's migrate job.

    Asserted with everything up to date, so the only reads are the scan itself:
    a candidate that genuinely needs re-projecting is *supposed* to have its
    payload read, and mixing the two phases would make the assertion untrue for
    the wrong reason. Checking the emitted SQL rather than memory keeps this
    honest on SQLite, where the rows are far too small to OOM anything.
    """
    from sqlalchemy import event

    with db.session_scope() as s:
        for name in ("alpha", "beta", "gamma"):
            s.add(_canonical(name))
    catalog_projection.refresh_tool_names(["alpha", "beta", "gamma"])

    seen = []

    def record(_conn, _cursor, statement, *_rest):
        seen.append(statement)

    engine = db.engine()
    event.listen(engine, "before_cursor_execute", record)
    try:
        summary = catalog_projection.refresh_candidates()
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert summary["candidates"] == 0, "fixture must leave nothing due, or refresh reads payloads legitimately"
    for column in ("effective_record", "provenance", "validation", "source_timestamps", "search_text"):
        offenders = _selects_from(seen, "catalog_tool_projection", column)
        assert not offenders, f"candidate scan read {column}: {offenders[:1]}"


def test_the_candidate_scan_still_sees_every_scheduling_column():
    """Narrowing the select must not quietly change who is judged due.

    Each branch of the loop keys off a different column, so a select that
    dropped one would still return rows -- just the wrong ones, silently. This
    pins one tool per reason: a stale version, a recorded error, and a deferral
    that is still in the future and must therefore be skipped.
    """
    now = utcnow()
    with db.session_scope() as s:
        for name in ("stale", "broken", "deferred", "current"):
            s.add(_canonical(name))
    catalog_projection.refresh_tool_names(["stale", "broken", "deferred", "current"])
    with db.session_scope() as s:
        s.get(CatalogToolProjection, "stale").projection_version = catalog_projection.PROJECTION_VERSION - 1
        s.get(CatalogToolProjection, "broken").status = catalog_projection.STATUS_ERROR
        s.get(CatalogToolProjection, "deferred").next_attempt_at = now + timedelta(hours=1)

    with db.session_scope() as s:
        due = {
            row.tool_name
            for row in s.execute(select(CatalogToolProjection)).scalars()
            if not (row.next_attempt_at is not None and row.next_attempt_at > now)
            and (row.projection_version != catalog_projection.PROJECTION_VERSION or row.status == STATUS_ERROR)
        }
    assert due == {"stale", "broken"}
    assert catalog_projection.refresh_candidates()["candidates"] == 2


def _row(source, payload, url="https://example.invalid/evidence"):
    return {"payload": payload, "source": source, "url": url, "observed": utcnow()}


def test_inference_fills_a_scalar_no_other_source_asserted():
    effective, evidence, _validation, _stamps = catalog_projection._assemble(
        "tool-a",
        [
            _row(catalog_projection.SOURCE_CANONICAL, {"title": "Tool A"}),
            _row(catalog_projection.SOURCE_INFERENCE, {"description": "Inferred summary."}),
        ],
    )
    assert effective["description"] == "Inferred summary."
    assert [item["source"] for item in evidence["description"]] == [catalog_projection.SOURCE_INFERENCE]


def test_inference_never_replaces_a_scalar_another_source_asserted():
    effective, evidence, _validation, _stamps = catalog_projection._assemble(
        "tool-b",
        [
            _row(catalog_projection.SOURCE_CANONICAL, {"description": "What Toolhub says."}),
            _row(catalog_projection.SOURCE_INFERENCE, {"description": "What the model guessed."}),
        ],
    )
    assert effective["description"] == "What Toolhub says."
    # The rejected inference stays visible as evidence rather than disappearing.
    inferred = [item for item in evidence["description"] if item["source"] == catalog_projection.SOURCE_INFERENCE]
    assert len(inferred) == 1
    assert inferred[0]["effective"] is False


def test_inference_never_extends_a_list_other_than_keywords():
    """The union merge that every other list source gets still must not apply here.

    `keywords` is the single exception and is tested below. Every other list
    field keeps the original guarantee: an inferred value never joins a list
    somebody else asserted.
    """
    effective, _evidence, _validation, _stamps = catalog_projection._assemble(
        "tool-c",
        [
            _row(catalog_projection.SOURCE_CANONICAL, {"audiences": ["editors"]}),
            _row(catalog_projection.SOURCE_INFERENCE, {"audiences": ["developers", "readers"]}),
        ],
    )
    assert effective["audiences"] == ["editors"]


def test_inference_extends_a_keyword_list_that_is_below_the_floor():
    """One keyword usually means the page mentioned one, not that one was chosen."""
    effective, _evidence, _validation, _stamps = catalog_projection._assemble(
        "tool-c",
        [
            _row(catalog_projection.SOURCE_CANONICAL, {"keywords": ["citations"]}),
            _row(catalog_projection.SOURCE_INFERENCE, {"keywords": ["links", "css"]}),
        ],
    )
    assert effective["keywords"] == ["citations", "links", "css"]


def test_inference_leaves_a_keyword_list_at_the_floor_alone():
    """Two is enough to suggest somebody chose them, so nothing is added."""
    effective, _evidence, _validation, _stamps = catalog_projection._assemble(
        "tool-d",
        [
            _row(catalog_projection.SOURCE_CANONICAL, {"keywords": ["citations", "references"]}),
            _row(catalog_projection.SOURCE_INFERENCE, {"keywords": ["links", "css"]}),
        ],
    )
    assert effective["keywords"] == ["citations", "references"]


def test_inferred_keywords_stop_at_the_ceiling():
    """The list is capped in total, not by how many the model happened to offer."""
    effective, _evidence, _validation, _stamps = catalog_projection._assemble(
        "tool-e",
        [
            _row(catalog_projection.SOURCE_CANONICAL, {"keywords": ["citations"]}),
            _row(
                catalog_projection.SOURCE_INFERENCE,
                {"keywords": ["a", "b", "c", "d", "e", "f", "g", "h"]},
            ),
        ],
    )
    assert len(effective["keywords"]) == catalog_projection.KEYWORD_FILL_CEILING
    assert effective["keywords"][0] == "citations"


def test_a_merged_keyword_still_says_it_was_inferred():
    """The exception waives the fill-only rule, not the provenance.

    Each value keeps its own evidence entry, so a reader can tell which keyword
    a maintainer supplied and which a model proposed. That per-value marking is
    what makes extending this list safe where a blanket union would not be.
    """
    effective, evidence, _validation, _stamps = catalog_projection._assemble(
        "tool-f",
        [
            _row(catalog_projection.SOURCE_CANONICAL, {"keywords": ["citations"]}),
            _row(catalog_projection.SOURCE_INFERENCE, {"keywords": ["links"]}),
        ],
    )
    assert effective["keywords"] == ["citations", "links"]
    by_value = {item["value"]: item for item in evidence["keywords"]}
    assert by_value["citations"]["source"] == catalog_projection.SOURCE_CANONICAL
    assert by_value["links"]["source"] == catalog_projection.SOURCE_INFERENCE
    assert by_value["links"]["effective"] is True
    assert by_value["links"]["confidence"] == catalog_projection.SOURCE_CONFIDENCE[catalog_projection.SOURCE_INFERENCE]


def test_inference_fills_a_list_nobody_asserted():
    effective, _evidence, _validation, _stamps = catalog_projection._assemble(
        "tool-d",
        [
            _row(catalog_projection.SOURCE_CANONICAL, {"title": "Tool D"}),
            _row(catalog_projection.SOURCE_INFERENCE, {"keywords": ["links", "css"]}),
        ],
    )
    assert effective["keywords"] == ["links", "css"]


def test_human_curation_still_outranks_inference():
    effective, _evidence, _validation, _stamps = catalog_projection._assemble(
        "tool-e",
        [
            _row(catalog_projection.SOURCE_INFERENCE, {"description": "Model text."}),
            _row(catalog_projection.SOURCE_CURATION, {"description": "Reviewed text."}),
        ],
    )
    assert effective["description"] == "Reviewed text."


def test_inference_is_gap_only_regardless_of_append_order():
    """The guarantee must not depend on the inference row being appended last.

    The scalar is still gap-only and the keyword list still puts the asserted
    value first, whichever order the rows arrive in. Only `keywords` extends,
    and only because one keyword is below KEYWORD_FILL_FLOOR.
    """
    inference = _row(catalog_projection.SOURCE_INFERENCE, {"description": "Model text.", "keywords": ["a"]})
    canonical = _row(catalog_projection.SOURCE_CANONICAL, {"description": "Canonical text.", "keywords": ["b"]})

    for rows in ([inference, canonical], [canonical, inference]):
        effective, _evidence, _validation, _stamps = catalog_projection._assemble("tool-g", rows)
        assert effective["description"] == "Canonical text."
        assert effective["keywords"] == ["b", "a"]


def _wiki_canonical(name, source, **fields):
    """A canonical row the wiki lanes wrote, rather than one synced from Toolhub."""
    row = _canonical(name, **fields)
    row.source = source
    return row


def test_a_user_script_reports_bugs_on_the_talk_page_beside_it():
    with db.session_scope() as s:
        s.add(
            _wiki_canonical(
                "userscript-en.wikipedia.org-alice-foo.js",
                SOURCE_WIKI_USERSCRIPT,
                url="https://en.wikipedia.org/wiki/User:Alice/foo.js",
            )
        )

    catalog_projection.refresh_tool_names(["userscript-en.wikipedia.org-alice-foo.js"])

    payload = catalog_projection.projection_payload("userscript-en.wikipedia.org-alice-foo.js")
    assert payload["record"]["bugtracker_url"] == "https://en.wikipedia.org/wiki/User_talk:Alice/foo.js"
    entry = next(item for item in payload["provenance"]["bugtracker_url"] if item["effective"])
    assert entry["source"] == catalog_projection.SOURCE_WIKI_TALK


def test_a_gadget_reports_bugs_on_the_talk_page_of_its_description_message():
    with db.session_scope() as s:
        s.add(
            _wiki_canonical(
                "gadget-fr.wikipedia.org-hotcat",
                SOURCE_WIKI_GADGET,
                title="HotCat",
                url="https://fr.wikipedia.org/wiki/Special:Gadgets#gadget-HotCat",
                for_wikis=["fr.wikipedia.org"],
            )
        )

    catalog_projection.refresh_tool_names(["gadget-fr.wikipedia.org-hotcat"])

    payload = catalog_projection.projection_payload("gadget-fr.wikipedia.org-hotcat")
    # Not Special:Gadgets, which is generated and has no talk page to post on.
    assert payload["record"]["bugtracker_url"] == "https://fr.wikipedia.org/wiki/MediaWiki_talk:Gadget-HotCat"


def test_a_stated_bug_tracker_keeps_the_field_against_the_derived_venue():
    """The venue is fill-only: it answers where nobody has, and never argues."""
    now = utcnow()
    name = "userscript-en.wikipedia.org-alice-foo.js"
    with db.session_scope() as s:
        s.add(_wiki_canonical(name, SOURCE_WIKI_USERSCRIPT, url="https://en.wikipedia.org/wiki/User:Alice/foo.js"))
        source = ToolinfoSource(url="https://alice.example/toolinfo.json", valid=True, last_fetched_at=now)
        s.add(source)
        s.flush()
        s.add(
            ToolinfoSourceItem(
                tool_name=name,
                source_id=source.id,
                source_url=source.url,
                payload={"bugtracker_url": "https://github.com/alice/foo/issues"},
                last_seen_at=now,
            )
        )

    catalog_projection.refresh_tool_names([name])

    payload = catalog_projection.projection_payload(name)
    assert payload["record"]["bugtracker_url"] == "https://github.com/alice/foo/issues"
    # The venue stays visible as evidence, so the tool page can still offer it.
    assert any(
        item["source"] == catalog_projection.SOURCE_WIKI_TALK and not item["effective"]
        for item in payload["provenance"]["bugtracker_url"]
    )


def test_a_toolhub_tool_gets_no_wiki_venue_invented_for_it():
    """It is not hosted on a wiki, so no wiki page is where its bugs go."""
    with db.session_scope() as s:
        s.add(_canonical("hay-directory", url="https://hay.toolforge.org/directory"))

    catalog_projection.refresh_tool_names(["hay-directory"])

    payload = catalog_projection.projection_payload("hay-directory")
    assert "bugtracker_url" not in payload["record"]


@pytest.mark.parametrize(
    ("title", "for_wikis"),
    [("", ["fr.wikipedia.org"]), ("HotCat", []), ("", [])],
)
def test_a_gadget_missing_its_wiki_or_its_name_gets_no_venue(title, for_wikis):
    """Half a title names half a page, and there is no half of a talk page.

    The user-script lane has the same shape and reaches it through the wiki
    source rule, which rejects a title carrying no source suffix -- 73 real
    pages, spelled like `User:X/common.js (1)`. This lane has no such rule to
    lean on, so the two fields it builds the title from are checked here.
    """
    with db.session_scope() as s:
        s.add(
            _wiki_canonical(
                "gadget-fr.wikipedia.org-broken",
                SOURCE_WIKI_GADGET,
                title=title,
                url="https://fr.wikipedia.org/wiki/Special:Gadgets#gadget-HotCat",
                for_wikis=for_wikis,
            )
        )

    catalog_projection.refresh_tool_names(["gadget-fr.wikipedia.org-broken"])

    payload = catalog_projection.projection_payload("gadget-fr.wikipedia.org-broken")
    assert "bugtracker_url" not in payload["record"]


def test_a_refresh_is_batched_no_matter_how_many_tools_it_is_handed(monkeypatch):
    """The deploy's migrate job is 512 MiB, and one batch has to fit in it.

    A `PROJECTION_VERSION` bump makes every row a candidate at once, which is
    the one time this path is asked for the whole catalogue. It was handing all
    of them to a single `_refresh_batch`, and the job was OOM-killed before it
    logged a line -- twice the same shape of defect, because `_republish` did
    it too. What is asserted is the property rather than the constant: no batch
    is larger than the batch size, however long the list.
    """
    seen = []

    def _record(names):
        seen.append(len(names))
        return {"requested": len(names), "refreshed": len(names), "changed": 0, "errors": 0}

    monkeypatch.setattr(catalog_projection, "_refresh_batch", _record)
    handed = [f"tool-{index}" for index in range(catalog_projection.REFRESH_BATCH_TOOLS * 2 + 7)]

    summary = catalog_projection.refresh_tool_names(handed)

    assert summary["refreshed"] == len(handed)
    assert sum(seen) == len(handed), "every tool has to be refreshed exactly once"
    assert max(seen) <= catalog_projection.REFRESH_BATCH_TOOLS, f"a batch of {max(seen)} defeats the bound"


def test_the_batch_size_is_smaller_than_the_number_a_run_may_take_on():
    """Otherwise the two are one number again and the bound does nothing."""
    assert catalog_projection.REFRESH_BATCH_TOOLS < catalog_projection.MAX_REFRESH_TOOLS


def test_a_deploy_migration_takes_a_slice_rather_than_the_whole_sweep():
    """The deploy's migrate job is the smallest of the three budgets.

    Measured on Toolforge, the full 20,000-tool sweep peaks at 331 MiB in a
    process doing nothing else. Migrate is not that process, and the same sweep
    OOM-killed it at 512 MiB twice, so what it may take on is bounded
    separately from what the hourly job may.
    """
    assert catalog_projection.MIGRATION_REFRESH_TOOLS <= catalog_projection.MAX_REFRESH_TOOLS
    assert catalog_projection.MIGRATION_REFRESH_TOOLS <= catalog_projection.REFRESH_BATCH_TOOLS


def _registry(session, pairs=(("en.wikipedia.org", "enwiki"), ("commons.wikimedia.org", "commonswiki"))):
    for wiki, dbname in pairs:
        session.add(WikiProject(wiki=wiki, dbname=dbname))


def test_one_wiki_spelled_two_ways_becomes_one_entry():
    """The defect: 1,888 distinct `for_wikis` values in two formats.

    Toolhub's own records carry dbnames and both wiki transcription lanes carry
    domains, so `enwiki` and `en.wikipedia.org` were two entries in every facet
    and two options in every filter, describing one place. The list merge is
    case-insensitive but not spelling-aware, so nothing collapsed them.
    """
    now = utcnow()
    with db.session_scope() as s:
        _registry(s)
        s.add(_canonical("alpha", for_wikis=["enwiki"]))
        source = ToolinfoSource(url="https://alpha.example/toolinfo.json", valid=True, last_fetched_at=now)
        s.add(source)
        s.flush()
        s.add(
            ToolinfoSourceItem(
                tool_name="alpha",
                source_id=source.id,
                source_url=source.url,
                payload={"for_wikis": ["en.wikipedia.org", "commons.wikimedia.org"]},
                last_seen_at=now,
            )
        )

    catalog_projection.refresh_tool_names(["alpha"])

    assert catalog_projection.projection_payload("alpha")["record"]["for_wikis"] == ["enwiki", "commonswiki"]


def test_a_wiki_the_registry_cannot_place_is_kept_as_it_stands():
    """Still what somebody said; dropping it loses a wiki we merely cannot reach."""
    with db.session_scope() as s:
        _registry(s)
        s.add(_canonical("beta", for_wikis=["en.wikipedia.org", "some-private.example"]))

    catalog_projection.refresh_tool_names(["beta"])

    assert catalog_projection.projection_payload("beta")["record"]["for_wikis"] == [
        "enwiki",
        "some-private.example",
    ]


def test_normalising_wikis_needs_no_registry_to_be_safe():
    """An empty registry must leave every value alone rather than blank them."""
    assert catalog_projection._canonical_wikis(["enwiki", "en.wikipedia.org"], {}) == [
        "enwiki",
        "en.wikipedia.org",
    ]


def test_structured_metadata_text_and_curation_validation_cover_all_shapes():
    assert catalog_projection._has_value(0) is True  # noqa: SLF001
    assert catalog_projection._value_text({"url": "https://example.org", "language": "en"}) == (  # noqa: SLF001
        "https://example.org en"
    )
    assert catalog_projection._value_text({"url": "", "language": "en"}) == "en"  # noqa: SLF001
    assert catalog_projection._value_text({"url": "", "language": ""}) == ""  # noqa: SLF001
    assert catalog_projection._value_text([{"url": "https://example.org"}, "label"]) == (  # noqa: SLF001
        "https://example.org label"
    )

    assert catalog_projection.field_validation("title", "Title") == {
        "valid": True,
        "state": "accepted",
    }
    assert catalog_projection.field_validation("privacy_policy_url", {})["valid"] is False
    patch, errors = catalog_projection.validate_curation_patch(  # noqa: SLF001
        {"privacy_policy_url": [{"language": "fr", "url": "https://example.org/privacy"}]}
    )
    assert patch == {}
    assert errors == [{"field": "privacy_policy_url", "message": "localized URL fields are not locally curatable"}]


def test_owner_curation_conflicts_fails_closed_when_the_canonical_row_is_missing():
    row = CatalogCuration(tool_name="missing-tool", patch={"title": "Owner title"}, owner_proof={})

    assert catalog_projection.owner_curation_conflicts(None, row) == ["title"]


def test_owner_curation_is_not_projected_for_a_non_wiki_canonical_source():
    now = utcnow()
    name = "non-wiki-owner-curation"
    source_url = "https://en.wikipedia.org/wiki/User:Alice/tool.js"
    with db.session_scope() as session:
        canonical = _canonical(name, title="Canonical title", url=source_url)
        canonical.source = catalog_projection.SOURCE_CANONICAL
        canonical.source_url = source_url
        session.add(canonical)
        _approved_owner_curation(
            session,
            name,
            source_url,
            now,
            {"title": "Owner title"},
            {"title": "Canonical title"},
        )

    catalog_projection.refresh_tool_names([name])

    projection = catalog_projection.projection_payload(name)
    assert projection["record"]["title"] == "Canonical title"
    assert not any(
        item["source"] == catalog_projection.SOURCE_OWNER_CURATION
        for item in projection["provenance"]["title"]
    )
