# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the Evolved-local catalog projection without mutating Toolhub data."""

from __future__ import annotations

import json
import logging
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError

from backend import (
    catalog_facets,
    db,
    facet_names,
    gadget_toolinfo,
    tool_shape,
    wiki_registry,
    wiki_sources,
    wikimedia_urls,
)
from backend.inference_enrichment import STATUS_READY as INFERENCE_READY
from backend.inference_enrichment import STATUS_REJECTED as INFERENCE_REJECTED
from backend.models import (
    LANE_GADGET,
    LANE_USER_SCRIPT,
    CanonicalToolCache,
    CatalogCuration,
    CatalogFacetValue,
    CatalogToolProjection,
    RepositoryAnalysisState,
    SourceAnalysisReport,
    ToolAssetCache,
    ToolInference,
    ToolinfoDiscovery,
    ToolinfoSource,
    ToolinfoSourceItem,
    UserScriptPage,
    WikiGadget,
    utcnow,
)
from backend.sync import (
    CURATION_KIND_WIKI_USERSCRIPT_OWNER,
    REVIEW_APPROVED,
    SOURCE_WIKI_GADGET,
    SOURCE_WIKI_USERSCRIPT,
    public_owner_proof,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

_log = logging.getLogger(__name__)

# 10: Fill MCP keyword gaps from explicit server titles in the catalog.
# 9: Verified owner edits are projected as their own source with revision
# provenance. Existing rows must be rebuilt so the owner overlay reaches reads.
# 8: The projection now carries the complete public metadata vocabulary needed
# by the detail page, including annotation fallbacks and localized URL values.
# Existing rows must re-project so the new evidence and effective values reach
# the data layer rather than only appearing for newly synchronized tools.
# 7: `for_wikis` is normalized to dbnames. The catalogue carried 1,888 distinct
# values in two formats -- Toolhub's dbnames and both wiki lanes' domains -- so
# the same wiki was two entries in every facet and two options in every filter.
# Every stored row has to re-project for the merge to actually collapse them.
# 6: wiki-hosted records carry the talk page beside them as `bugtracker_url`.
# The field is new to every one of them, and a stored row looks current to the
# sweep until the version says otherwise, so without this bump the change would
# have been correct and reached nothing.
# 5: user-script rows are attributed to the wiki that hosts them rather than
# to Toolhub. Every version-4 row synthesized from a wiki names the wrong
# source, so they must all re-project; and because the projection had no way to
# notice a changed canonical record until this version either, the re-projection
# is also what finally carries every licence the census has been storing.
# 4: purpose annotations (tasks, audiences) are lifted out of `annotations`.
# Version 3 was already used for Wikimedia user-script maintainership, so
# existing version-3 rows must all re-project.
PROJECTION_VERSION = 10
# Version 10 only adds keyword evidence. Existing v9 projections remain usable
# while the scheduled refresh rebuilds them in bounded batches.
READABLE_PROJECTION_VERSIONS = frozenset({9, PROJECTION_VERSION})
# Measured 2026-08-27: this sweep costs 0.046s a tool and was capped at 500,
# so it finished in 23 seconds of its hour against a catalogue of 53,178. The cap is
# a safety rail against a runaway loop, not a throughput setting; sized here so
# the whole catalogue is reachable within one run's share of the interval.
MAX_REFRESH_TOOLS = 20_000
# How many tools one refresh transaction holds at once, which is a different
# question from how many are worth considering in a run. They were the same
# number until a `PROJECTION_VERSION` bump made every row a candidate and the
# deploy's migrate job was OOM-killed before it printed a line: a full sweep
# handed `_refresh_batch` all 20,000 at once. Measured on the same code path,
# 3,000 tools cost 281 MiB against a 512 MiB container, so 20,000 was never
# survivable -- it only ever ran with a handful of candidates, which is why it
# looked fine for five versions. Sized so a batch stays near 190 MiB, and the
# cap above keeps deciding how much work a run takes on.
REFRESH_BATCH_TOOLS = 2_000
# What one deploy migration may take on, which is smaller again. Measured on
# Toolforge: the full 20,000-tool sweep peaks at 331 MiB and runs for 9m45s in
# a process that does nothing else, which is the hourly job and is fine. The
# deploy's migrate job is not that process -- it has already run some thirty
# other migrations by the time it gets here -- and the same sweep OOM-killed it
# at 512 MiB twice. The sweep is a backstop, so the deploy takes a slice and
# leaves the rest to the job built for it.
MIGRATION_REFRESH_TOOLS = 2_000
STATUS_READY = "ready"
STATUS_ERROR = "error"

SOURCE_CANONICAL = "official_toolhub"
SOURCE_CRAWLER = "official_toolinfo"
SOURCE_DISCOVERY = "self_hosted_toolinfo"
SOURCE_REPOSITORY = "repository_analysis"
SOURCE_WIKIMEDIA_USER_SCRIPT = "wikimedia_user_script"
SOURCE_CURATION = "evolved_curation"
SOURCE_OWNER_CURATION = "verified_wiki_user_script_owner"
SOURCE_GADGET = "wiki_gadget_definition"
SOURCE_INFERENCE = "llm_inference"
SOURCE_WIKI_TALK = "wiki_talk_page"
SOURCE_TITLE_KEYWORD = "catalog_title_keyword"
_MCP_SERVER_TITLE = re.compile(r"\b(?:mcp|model context protocol)[\s-]+server\b", re.IGNORECASE)

# Sources that may only fill a gap. A fill-only source contributes a field
# when no other source established one, and is otherwise evidence and nothing
# more -- it can never replace, and for a list field can never extend, what
# somebody else already said.
#
# Scalars are gap-only for every source already, because `_assemble` keeps the
# first writer. Lists are not: they union, so an inferred keyword would land in
# a list a human curated. Naming the constraint here rather than relying on
# where the source happens to be appended keeps it true if that order changes.
FILL_ONLY_SOURCES = frozenset({SOURCE_INFERENCE, SOURCE_WIKI_TALK, SOURCE_TITLE_KEYWORD})

# The one exception, and it is deliberately narrow. `keywords` is the field
# where "somebody already said something" is least likely to mean the list is
# finished: a user script that arrived with a single keyword has one because
# that is what its page happened to mention, not because a maintainer decided
# one was enough. Below KEYWORD_FILL_FLOOR an inferred keyword may extend the
# list, up to KEYWORD_FILL_CEILING entries in total.
#
# The floor reads the list as it stands before inference is merged, so a tool
# with one curated keyword can reach the ceiling while a tool with two is left
# alone entirely. That is the intended shape rather than a rounding of it: two
# keywords is enough to suggest somebody chose them.
#
# Nothing about provenance is waived. Each merged value keeps its own evidence
# entry carrying `source: inference` and `confidence: 40`, and `effective` is
# computed per value, so a reader can always tell which keywords a maintainer
# supplied and which a model proposed. That is the whole reason this exception
# is safe to make here and would not be safe as a blanket union.
KEYWORD_FILL_FLOOR = 2
KEYWORD_FILL_CEILING = 6

# A canonical row records where it came from, and the projection must report
# that rather than assume. Labelling a synthesized gadget record
# `official_toolhub` would have every card, facet and evidence panel say
# Toolhub asserted something it has never heard of.
#
# Every row source that this module synthesizes belongs here. Falling through to
# the `SOURCE_CANONICAL` default is not a neutral outcome: it is that same false
# claim, made silently. User scripts went that way for 37,863 rows, which is why
# the mapping is now written as one entry per wiki source rather than one entry.
PROJECTION_SOURCE_BY_ROW = {
    SOURCE_WIKI_GADGET: SOURCE_GADGET,
    SOURCE_WIKI_USERSCRIPT: SOURCE_WIKIMEDIA_USER_SCRIPT,
}

LIST_FIELDS = (
    "keywords",
    "for_wikis",
    "technology_used",
    "tasks",
    "audiences",
    "available_ui_languages",
    "content_types",
    "subject_domains",
    "sponsor",
    "url_alternates",
    "user_docs_url",
    "developer_docs_url",
    "feedback_url",
    "privacy_policy_url",
)
SCALAR_FIELDS = (
    "title",
    "subtitle",
    "description",
    "url",
    "repository",
    "icon",
    "tool_type",
    "license",
    "api_url",
    "bot_username",
    "openhub_id",
    "wikidata_qid",
    "replaced_by",
    "tool",
    "bugtracker_url",
    "translate_url",
    "toolinfo_url",
)
PROJECTED_FIELDS = (*SCALAR_FIELDS, *LIST_FIELDS)
# Toolhub accepts annotations as a fallback for these fields. The top-level
# value wins when both are populated; copying only an empty/missing core value
# to the merge boundary keeps that rule true for every source, not just the
# purpose fields that originally motivated the projection.
ANNOTATION_FALLBACK_FIELDS = frozenset(
    {
        "api_url",
        "audiences",
        "available_ui_languages",
        "bugtracker_url",
        "content_types",
        "developer_docs_url",
        "feedback_url",
        "for_wikis",
        "icon",
        "privacy_policy_url",
        "replaced_by",
        "repository",
        "subject_domains",
        "tasks",
        "tool_type",
        "translate_url",
        "user_docs_url",
        "url",
        "wikidata_qid",
    }
)
MULTILINGUAL_URL_FIELDS = frozenset(
    {
        "url_alternates",
        "user_docs_url",
        "developer_docs_url",
        "feedback_url",
        "privacy_policy_url",
    }
)
URL_FIELDS = frozenset(
    {
        "url",
        "repository",
        "icon",
        "api_url",
        "bugtracker_url",
        "translate_url",
        "toolinfo_url",
    }
    | MULTILINGUAL_URL_FIELDS
)
MAX_URL_LENGTH = 2000
# The background probe stores one checked value per field. Localized fields can
# contain several URLs, so they receive syntax validation in the projection but
# are not sent through the single-value reachability cursor.
PROBED_URL_FIELDS = frozenset(URL_FIELDS - MULTILINGUAL_URL_FIELDS)
FACET_FIELDS = facet_names.PROJECTED_FIELD_TO_STORAGE
SOURCE_CONFIDENCE = {
    SOURCE_CANONICAL: 100,
    SOURCE_CRAWLER: 95,
    SOURCE_DISCOVERY: 80,
    SOURCE_REPOSITORY: 75,
    SOURCE_WIKIMEDIA_USER_SCRIPT: 95,
    SOURCE_CURATION: 100,
    SOURCE_OWNER_CURATION: 100,
    # A wiki is authoritative about what it deploys, so this outranks a
    # toolinfo.json found by guessing at an origin or inferred from a
    # repository. It stays under anything a person wrote about the tool: a
    # gadget definition states deployment facts and never claims to describe
    # what the tool is for.
    SOURCE_GADGET: 90,
    # Read off source code by a language model. Lowest of any source on
    # purpose: it is the only one that produces a value nobody ever asserted,
    # and `FILL_ONLY_SOURCES` already stops it reaching a field that has one.
    SOURCE_INFERENCE: 40,
    # A venue derived from a page title, not a tracker anybody nominated. The
    # derivation itself is exact -- MediaWiki pairs the namespaces, so the talk
    # page genuinely is where that page is discussed -- but it ranks below
    # repository analysis because that reads something the maintainer wrote,
    # and above inference because it guesses at nothing.
    SOURCE_WIKI_TALK: 60,
    SOURCE_TITLE_KEYWORD: 60,
}

# Report section -> CatalogFacetValue.field for signals detected in source.
# Named apart from the declared FACET_FIELDS vocabulary: "detected_technology"
# is what the analyzer found in the code, "technology" is what the toolinfo
# record claims. They are different assertions and must stay distinguishable.
ANALYZER_FACET_FIELDS = (
    ("dependencies", "dependency"),
    ("apis", "wikimedia_api"),
    ("technology", "detected_technology"),
)


def _clean_name(value: Any) -> str:  # noqa: ANN401 - job/API input
    return str(value or "").strip()[:255]


def _clean_text(value: Any) -> str:  # noqa: ANN401 - public metadata
    return " ".join(str(value or "").split()).strip()


def _has_value(value: Any) -> bool:  # noqa: ANN401 - public metadata
    if value is None:
        return False
    if isinstance(value, str):
        return bool(_clean_text(value))
    if isinstance(value, list | dict):
        return bool(value)
    return True


def _value_text(value: Any) -> str:  # noqa: ANN401 - structured public metadata
    """Return searchable/display text without destroying structured values."""
    if isinstance(value, dict):
        preferred = []
        if _has_value(value.get("url")):
            preferred.append(value.get("url"))
        if _has_value(value.get("language")):
            preferred.append(value.get("language"))
        if preferred:
            return " ".join(_clean_text(item) for item in preferred if _has_value(item))
        return " ".join(_clean_text(item) for item in value.values() if _has_value(item))
    if isinstance(value, list):
        return " ".join(_value_text(item) for item in value if _has_value(item))
    return _clean_text(value)


def _value_key(value: Any) -> str:  # noqa: ANN401 - structured public metadata
    """Build a stable comparison key while retaining the original value."""
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).casefold()
    return _value_text(value).casefold()


def _values(value: Any) -> list[Any]:  # noqa: ANN401 - public metadata
    if isinstance(value, list):
        return [item for item in value if _has_value(item)]
    return [value] if _has_value(value) else []


def _iso(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") + "Z" if value is not None else ""


def _localized_text(value: Any) -> str:  # noqa: ANN401 - localized Toolhub fields
    if isinstance(value, dict):
        for key in ("en", "mul"):
            if text := _clean_text(value.get(key)):
                return text
        for candidate in value.values():
            if text := _clean_text(candidate):
                return text
    return _clean_text(value)


def _url_validation(value: Any) -> dict[str, Any]:  # noqa: ANN401 - public metadata
    text = _clean_text(value)
    if not text:
        return {"valid": True, "state": "empty"}
    try:
        parsed = urlparse(text)
        _ = parsed.port  # urllib validates the port when it is accessed.
    except ValueError:
        return {"valid": False, "state": "invalid", "reason": "Use an absolute HTTP or HTTPS URL."}
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return {"valid": False, "state": "invalid", "reason": "Use an absolute HTTP or HTTPS URL."}
    if parsed.username or parsed.password:
        return {"valid": False, "state": "invalid", "reason": "Credentials are not allowed in public URLs."}
    return {"valid": True, "state": "syntax_valid"}


def field_validation(field: str, value: Any) -> dict[str, Any]:  # noqa: ANN401 - public metadata
    """Validate direct and localized URL claims without flattening their shape."""
    if field not in URL_FIELDS:
        return {"valid": True, "state": "accepted"}
    if field in MULTILINGUAL_URL_FIELDS:
        candidate = value.get("url") if isinstance(value, dict) else value
        if not _has_value(candidate):
            return {"valid": False, "state": "invalid", "reason": "A localized URL must contain a URL."}
        return _url_validation(candidate)
    return _url_validation(value)


def _casefold_deduped_list(raw: list[Any]) -> list[str]:
    """Bound a curated list value, deduping casefolded but keeping the first spelling.

    Facet rows are unique on the casefolded value, so "OCR" and "ocr" would
    collide at projection time.
    """
    seen: set[str] = set()
    clean: list[str] = []
    for item in raw:
        text = _clean_text(item)[:255]
        if text and text.casefold() not in seen:
            seen.add(text.casefold())
            clean.append(text)
    return clean[:50]


def validate_curation_patch(value: Any) -> tuple[dict[str, Any], list[dict[str, str]]]:  # noqa: ANN401
    """Bound and validate a proposed public correction before persistence."""
    if not isinstance(value, dict):
        return {}, [{"field": "patch", "message": "patch must be an object"}]
    patch: dict[str, Any] = {}
    errors: list[dict[str, str]] = []
    for field, raw in value.items():
        if field not in PROJECTED_FIELDS:
            errors.append({"field": str(field), "message": "field is not locally curatable"})
            continue
        if field in MULTILINGUAL_URL_FIELDS:
            errors.append({"field": field, "message": "localized URL fields are not locally curatable"})
            continue
        if field in LIST_FIELDS:
            if not isinstance(raw, list):
                errors.append({"field": field, "message": "value must be a list"})
                continue
            patch[field] = _casefold_deduped_list(raw)
            continue
        clean_value = _clean_text(raw)[:4000]
        if field in URL_FIELDS:
            result = _url_validation(clean_value)
            if not result["valid"]:
                errors.append({"field": field, "message": str(result.get("reason") or "invalid URL")})
                continue
            clean_value = clean_value[:MAX_URL_LENGTH]
        patch[field] = clean_value
    if not patch and not errors:
        errors.append({"field": "patch", "message": "patch must contain at least one supported field"})
    return patch, errors


def _same_origin_toolinfo(tool_url: str, source_url: str) -> bool:
    """Require self-hosted toolinfo evidence to stay on the tool's origin."""
    if not tool_url or not source_url:
        return False
    tool = urlparse(tool_url)
    source = urlparse(source_url)
    tool_port = tool.port or (443 if tool.scheme == "https" else 80)
    source_port = source.port or (443 if source.scheme == "https" else 80)
    return (tool.scheme, tool.hostname, tool_port) == (source.scheme, source.hostname, source_port)


def _report_patch(row: SourceAnalysisReport | None) -> dict[str, Any]:
    report = row.report if row is not None and isinstance(row.report, dict) else {}
    suggestions = report.get("suggestions") if isinstance(report.get("suggestions"), dict) else {}
    patch = suggestions.get("toolinfoPatch")
    return patch if isinstance(patch, dict) else {}


def _latest_reports(s: Any, names: list[str]) -> dict[str, SourceAnalysisReport]:  # noqa: ANN401
    """Get the newest report per tool, handling NULL timestamps correctly.

    Uses NULLs-last ordering to prefer reviewed_at over created_at,
    with id tiebreak for determinism. Matches graph_enrichment._latest_reports.
    """
    rows = list(
        s.execute(
            select(SourceAnalysisReport)
            .where(SourceAnalysisReport.tool_name.in_(names), SourceAnalysisReport.review_status == REVIEW_APPROVED)
            .order_by(
                SourceAnalysisReport.tool_name,
                SourceAnalysisReport.reviewed_at.is_(None),  # NULLs last
                SourceAnalysisReport.reviewed_at.desc(),
                SourceAnalysisReport.created_at.desc(),
                SourceAnalysisReport.id.desc(),
            )
        ).scalars()
    )
    out: dict[str, SourceAnalysisReport] = {}
    for row in rows:
        if row.tool_name:
            out.setdefault(row.tool_name, row)
    return out


def _latest_report_times(s: Session) -> dict[str, datetime]:
    """Get the newest report timestamp for each tool without loading full report rows.

    Returns a dict mapping tool_name -> timestamp of the newest report, preferring
    reviewed_at over created_at (via coalesce). Filters to REVIEW_APPROVED reports.
    Uses the same coalesce logic as _latest_reports to ensure consistency.
    """
    rows = list(
        s.execute(
            select(
                SourceAnalysisReport.tool_name,
                func.max(func.coalesce(SourceAnalysisReport.reviewed_at, SourceAnalysisReport.created_at)).label(
                    "latest_timestamp"
                ),
            )
            .where(SourceAnalysisReport.review_status == REVIEW_APPROVED)
            .group_by(SourceAnalysisReport.tool_name)
        )
    )
    return {row.tool_name: row.latest_timestamp for row in rows if row.tool_name}


def _add_inference_sources(s: Session, names: list[str], sources: dict[str, list[dict[str, Any]]]) -> None:
    """Add what a model read off each tool's source, where the reading still holds.

    Its own function rather than another block in `_sources_by_tool`: every
    other source there is a transcription that can be re-checked against what it
    transcribed, and this one carries a freshness rule none of them needs.

    Appended last for readability only. `_assemble` sorts fill-only sources to
    the end itself, so nothing depends on where this lands.
    """
    inferences = s.execute(
        select(ToolInference, UserScriptPage)
        .join(UserScriptPage, ToolInference.page_id == UserScriptPage.id)
        .where(
            ToolInference.tool_name.in_(names),
            ToolInference.status == INFERENCE_READY,
            ToolInference.lane == LANE_USER_SCRIPT,
        )
    ).all()
    for row, page in inferences:
        # A payload that no longer matches the page's current bytes is dropped
        # rather than shown as stale. A reading of source code that has since
        # changed can only be re-taken, and until it is there is nothing to stand
        # behind. The row stays, so the sweep still knows the page was tried.
        if isinstance(row.payload, dict) and row.payload and row.source_fingerprint == page.fingerprint:
            sources[row.tool_name].append(
                {
                    "payload": row.payload,
                    "source": SOURCE_INFERENCE,
                    "url": wiki_sources.page_url(page.wiki, page.title),
                    "observed": row.checked_at,
                }
            )
    _add_gadget_inference_sources(s, names, sources)


def _add_gadget_inference_sources(s: Session, names: list[str], sources: dict[str, list[dict[str, Any]]]) -> None:
    """Add the keywords a model read off each gadget's own description.

    Split from the user-script arm rather than folded into it because the two
    validate against different things: a script's answer is checked against the
    bytes it was read from, a gadget's against a hash of the description its
    wiki shows now. One query cannot express both, since the gadget side has no
    stored digest to join on -- `gadget_fingerprint` composes it per row from
    the code digest the fetcher stored and the description beside it.

    The link is `page_id`, which in this lane holds `wiki_gadgets.id`; see
    `ToolInference.page_id` for why the two lanes may share that column only
    while `lane` is read with it.
    """
    from backend import inference_enrichment  # noqa: PLC0415 - deferred; that module imports from this one

    rows = s.execute(
        select(ToolInference, WikiGadget)
        .join(WikiGadget, ToolInference.page_id == WikiGadget.id)
        .where(
            ToolInference.tool_name.in_(names),
            ToolInference.status == INFERENCE_READY,
            ToolInference.lane == LANE_GADGET,
            WikiGadget.deleted_at.is_(None),
        )
    ).all()
    for row, gadget in rows:
        # Same rule as the script arm, against the source this lane actually
        # read: a wiki that has since rewritten its description gets no keywords
        # from the old one, and the gadget returns to the sweep's window.
        if not (isinstance(row.payload, dict) and row.payload):
            continue
        current = inference_enrichment.gadget_fingerprint(gadget.description, gadget.body_fingerprint)
        if row.source_fingerprint != current:
            continue
        sources[row.tool_name].append(
            {
                "payload": row.payload,
                "source": SOURCE_INFERENCE,
                # Both lanes publish under `llm_inference`, because both are the
                # same kind of claim and the projection ranks them alike. The
                # lane travels beside it so the tool page can say which text was
                # actually read: this one read the maintainer's description, and
                # a mark that said "source code" of it would be false.
                "lane": LANE_GADGET,
                "url": gadget_toolinfo.gadget_url(gadget.wiki, gadget.name),
                "observed": row.checked_at,
            }
        )


def _talk_venue(record: dict[str, Any], row_source: str, tool_url: str) -> str:
    """Return where a wiki-hosted tool's problems get reported, or "".

    Only the two wiki lanes have one. A Toolhub tool either names its own bug
    tracker or has none, and giving it a wiki page would point reports at a
    wiki that does not host it.

    The two lanes reach the venue by different titles. A user script is a page,
    so the page beside it is the venue. A gadget is not: its catalogue URL is
    an anchor into the generated `Special:Gadgets` listing, which has no talk
    page of its own, so the venue is the talk page of the gadget's description
    message -- the one per-gadget page every wiki has without anybody creating
    it.
    """
    if row_source == SOURCE_WIKI_USERSCRIPT:
        page = wiki_sources.wiki_source(tool_url)
        return wiki_sources.talk_url(page.domain, page.title) if page is not None else ""
    if row_source == SOURCE_WIKI_GADGET:
        wikis = _values(record.get("for_wikis"))
        name = _clean_text(record.get("title"))
        if not wikis or not name:
            return ""
        return wiki_sources.talk_url(_clean_text(wikis[0]), f"{wiki_sources.GADGET_PREFIX}{name}")
    return ""


def _derived_wiki_sources(record: dict[str, Any], row_source: str, observed: datetime | None) -> list[dict[str, Any]]:
    """Return what hosting on a wiki already implies, as sources.

    Neither is a claim the record makes; both are the page itself. A user
    script's own page is the repository, because there is nowhere else its code
    lives. The talk page beside a script -- or beside a gadget's description
    message -- is where its problems get reported, because that is what a talk
    page is for.

    Grouped in one helper rather than inline because they answer the same
    question, and because the loop that held them is the projection's single
    ordered pass over every source and stays readable only while it reads as a
    list of sources rather than of derivations.
    """
    derived: list[dict[str, Any]] = []
    tool_url = _clean_text(record.get("url"))
    if not _url_validation(tool_url)["valid"]:
        tool_url = ""
    if wikimedia_urls.user_space_javascript_page(tool_url) is not None:
        derived.append(
            {
                "payload": {"repository": tool_url},
                "source": SOURCE_WIKIMEDIA_USER_SCRIPT,
                "url": tool_url,
                "observed": observed,
            }
        )
    # Fill-only, so this reaches `bugtracker_url` only where nothing else
    # claimed it: a maintainer who named a tracker keeps it, and `_assemble`
    # orders every asserting source ahead of this one.
    if venue := _talk_venue(record, row_source, tool_url):
        derived.append(
            {"payload": {"bugtracker_url": venue}, "source": SOURCE_WIKI_TALK, "url": venue, "observed": observed}
        )
    return derived


def _source_value_fingerprint(value: Any) -> str | tuple[str, ...]:  # noqa: ANN401 - canonical cache JSON
    """Compare census lists without treating a harmless list reordering as a conflict."""
    if isinstance(value, list):
        return tuple(
            sorted(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for item in value)
        )
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def owner_curation_conflicts(canonical: CanonicalToolCache | None, row: CatalogCuration) -> list[str]:
    """Find owner-edited fields whose source page or census baseline has changed."""
    patch = row.patch if isinstance(row.patch, dict) else {}
    fields = sorted(patch)
    record = canonical.record if canonical is not None and isinstance(canonical.record, dict) else None
    proof = row.owner_proof if isinstance(row.owner_proof, dict) else {}
    if (
        not fields
        or canonical is None
        or canonical.source != SOURCE_WIKI_USERSCRIPT
        or record is None
        or not proof.get("sourceUrl")
        or proof.get("sourceUrl") != canonical.source_url
    ):
        return fields

    baseline = row.base_source_values if isinstance(row.base_source_values, dict) else {}
    return [
        field
        for field in fields
        if field not in baseline
        or _source_value_fingerprint(baseline[field]) != _source_value_fingerprint(record.get(field))
    ]


def _sources_by_tool(  # noqa: C901 - source joins stay explicit and auditable.
    s: Session, names: list[str], reports: dict[str, SourceAnalysisReport] | None = None
) -> dict[str, list[dict[str, Any]]]:
    sources: dict[str, list[dict[str, Any]]] = defaultdict(list)
    canonical_rows = list(
        s.execute(select(CanonicalToolCache).where(CanonicalToolCache.tool_name.in_(names))).scalars()
    )
    canonical_by_name = {row.tool_name: row for row in canonical_rows}
    for row in canonical_rows:
        if isinstance(row.record, dict):
            source = PROJECTION_SOURCE_BY_ROW.get(row.source, SOURCE_CANONICAL)
            sources[row.tool_name].append(
                {"payload": row.record, "source": source, "url": row.source_url, "observed": row.fetched_at}
            )
            sources[row.tool_name].extend(_derived_wiki_sources(row.record, row.source, row.fetched_at))
            title = _clean_text(row.record.get("title"))
            if not _values(row.record.get("keywords")) and _MCP_SERVER_TITLE.search(title):
                sources[row.tool_name].append(
                    {
                        "payload": {"keywords": ["mcp"]},
                        "source": SOURCE_TITLE_KEYWORD,
                        "url": row.source_url,
                        "observed": row.fetched_at,
                    }
                )

    crawler_rows = s.execute(
        select(ToolinfoSourceItem, ToolinfoSource)
        .join(ToolinfoSource, ToolinfoSourceItem.source_id == ToolinfoSource.id)
        .where(ToolinfoSourceItem.tool_name.in_(names), ToolinfoSource.valid.is_(True))
        .order_by(ToolinfoSource.official_id.is_(None), ToolinfoSource.official_id, ToolinfoSource.id)
    ).all()
    for item, source in crawler_rows:
        if isinstance(item.payload, dict):
            sources[item.tool_name].append(
                {
                    "payload": item.payload,
                    "source": SOURCE_CRAWLER,
                    "url": item.source_url,
                    "observed": source.last_fetched_at or item.last_seen_at,
                }
            )

    discoveries = s.execute(
        select(ToolinfoDiscovery).where(ToolinfoDiscovery.tool_name.in_(names), ToolinfoDiscovery.status == "found")
    ).scalars()
    for row in discoveries:
        if isinstance(row.payload, dict) and row.toolinfo_url and _same_origin_toolinfo(row.tool_url, row.toolinfo_url):
            sources[row.tool_name].append(
                {
                    "payload": row.payload,
                    "source": SOURCE_DISCOVERY,
                    "url": row.toolinfo_url,
                    "observed": row.checked_at,
                }
            )

    if reports is None:
        reports = _latest_reports(s, names)
    repository_rows = {
        row.tool_name: row
        for row in s.execute(
            select(RepositoryAnalysisState).where(RepositoryAnalysisState.tool_name.in_(names))
        ).scalars()
    }
    for name, report in reports.items():
        if patch := _report_patch(report):
            repository = repository_rows.get(name)
            sources[name].append(
                {
                    "payload": patch,
                    "source": SOURCE_REPOSITORY,
                    "url": repository.repository_url if repository is not None else report.source_label,
                    "observed": report.reviewed_at or report.created_at,
                }
            )

    curations = s.execute(
        select(CatalogCuration)
        .where(
            CatalogCuration.tool_name.in_(names),
            CatalogCuration.review_status == REVIEW_APPROVED,
            CatalogCuration.deleted_at.is_(None),
        )
        .order_by(CatalogCuration.modified_at, CatalogCuration.id)
    ).scalars()
    for row in curations:
        if isinstance(row.patch, dict) and row.edit_kind != CURATION_KIND_WIKI_USERSCRIPT_OWNER:
            sources[row.tool_name].append(
                {
                    "payload": row.patch,
                    "source": SOURCE_CURATION,
                    "url": f"/v1/catalog/curations/{row.id}/",
                    "observed": row.reviewed_at or row.modified_at,
                }
            )

    _append_owner_curation_sources(s, names, canonical_by_name, sources)
    _add_inference_sources(s, names, sources)
    return sources


def _append_owner_curation_sources(
    s: Session,
    names: list[str],
    canonical_by_name: dict[str, CanonicalToolCache],
    sources: dict[str, list[dict[str, Any]]],
) -> None:
    """Append approved owner revisions only while their wiki source is current."""
    owner_curations = s.execute(
        select(CatalogCuration)
        .where(
            CatalogCuration.tool_name.in_(names),
            CatalogCuration.review_status == REVIEW_APPROVED,
            CatalogCuration.deleted_at.is_(None),
            CatalogCuration.edit_kind == CURATION_KIND_WIKI_USERSCRIPT_OWNER,
        )
        .order_by(CatalogCuration.created_at, CatalogCuration.id)
    ).scalars()
    for row in owner_curations:
        canonical_row = canonical_by_name.get(row.tool_name)
        if (
            not isinstance(row.patch, dict)
            or canonical_row is None
            or canonical_row.source != SOURCE_WIKI_USERSCRIPT
            or not isinstance(canonical_row.record, dict)
        ):
            continue
        base_source_values = row.base_source_values if isinstance(row.base_source_values, dict) else {}
        sources[row.tool_name].append(
            {
                "payload": row.patch,
                "source": SOURCE_OWNER_CURATION,
                "url": f"/v1/catalog/curations/{row.id}/",
                "observed": row.reviewed_at or row.modified_at,
                "revisionId": row.id,
                "ownerProof": public_owner_proof(row.owner_proof),
                "baseSourceValues": base_source_values,
                "currentSourceValues": {field: canonical_row.record.get(field) for field in row.patch},
                "conflictFields": owner_curation_conflicts(canonical_row, row),
            }
        )


def _lift_annotations(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply Toolhub's core-over-annotation fallback at the merge boundary."""
    annotations = payload.get("annotations")
    if not isinstance(annotations, dict):
        return payload
    lifted = {
        field: annotations[field]
        for field in ANNOTATION_FALLBACK_FIELDS
        if not _has_value(payload.get(field)) and _has_value(annotations.get(field))
    }
    return {**payload, **lifted} if lifted else payload


def _canonical_wikis(values: list[Any], dbnames: dict[str, str]) -> list[Any]:
    """Rewrite every spelling of a wiki to its dbname.

    Applied to the values rather than to one source, because every source
    spells this differently: Toolhub's own records carry dbnames, both wiki
    transcription lanes carry domains, and repository analysis carries whatever
    the repository said. Normalizing here is what makes `enwiki` and
    `en.wikipedia.org` merge in `effective` instead of surviving as two
    entries -- the list merge below is case-insensitive but not spelling-aware,
    so without this the same wiki is counted twice in every facet.

    A value the registry cannot place is kept as it stands. It is still what
    somebody said, and dropping it would lose a wiki this deployment merely
    cannot reach.
    """
    return [dbnames.get(_clean_text(value).casefold(), value) for value in values]


def _field_evidence(
    field: str, values: list[Any], source_row: dict[str, Any], source: str, observed: str
) -> list[dict[str, Any]]:
    """Build validated evidence entries while retaining the original value shape."""
    entries = []
    for value in values:
        entry = {
            "value": value,
            "source": source,
            "sourceUrl": source_row.get("url") or "",
            "observedAt": observed,
            "confidence": SOURCE_CONFIDENCE[source],
            "effective": False,
            **field_validation(field, value),
        }
        # Absent unless a source declares one, so every row written before this
        # existed keeps the shape it had and no reader has to tell "no lane"
        # from "the old default".
        if lane := source_row.get("lane"):
            entry["lane"] = lane
        if source == SOURCE_OWNER_CURATION:
            entry.update(
                {
                    "revisionId": source_row.get("revisionId"),
                    "ownerProof": source_row.get("ownerProof") or {},
                    "conflict": field in source_row.get("conflictFields", ()),
                    "baseSourceValue": source_row.get("baseSourceValues", {}).get(field),
                    "currentSourceValue": source_row.get("currentSourceValues", {}).get(field),
                }
            )
        entries.append(entry)
    return entries


def _apply_curation_overlay(
    effective: dict[str, Any],
    evidence: dict[str, list[dict[str, Any]]],
    curations: dict[str, Any],
    source: str,
) -> None:
    """Apply validated local corrections without changing their evidence."""
    for field, value in curations.items():
        field_evidence = [item for item in evidence[field] if item["source"] == source]
        if field not in URL_FIELDS or any(item.get("valid") for item in field_evidence):
            effective[field] = value


def _owner_clear_evidence(
    field: str, payload: dict[str, Any], source_row: dict[str, Any], observed: str
) -> dict[str, Any]:
    """Record an approved owner revision that intentionally clears one field."""
    entry = _field_evidence(field, [payload[field]], source_row, SOURCE_OWNER_CURATION, observed)[0]
    entry.update({"cleared": True, "valid": True, "state": "cleared"})
    entry.pop("reason", None)
    return entry


def _record_curation_overlay(
    field: str,
    payload: dict[str, Any],
    source: str,
    source_row: dict[str, Any],
    curation_overlays: dict[str, dict[str, Any]],
) -> None:
    """Record the local overlay allowed to replace one field."""
    target = curation_overlays.get(source)
    if target is not None and not (source == SOURCE_OWNER_CURATION and field in source_row.get("conflictFields", ())):
        target[field] = payload.get(field)


def _assemble(  # noqa: C901, PLR0912 - precedence and evidence must remain in one ordered pass.
    name: str, sources: list[dict[str, Any]], dbnames: dict[str, str] | None = None
) -> tuple[dict, dict, dict, dict]:
    effective: dict[str, Any] = {"name": name}
    evidence: dict[str, list[dict[str, Any]]] = defaultdict(list)
    source_timestamps: dict[str, str] = {}
    curations: dict[str, Any] = {}
    owner_curations: dict[str, Any] = {}
    curation_overlays = {SOURCE_CURATION: curations, SOURCE_OWNER_CURATION: owner_curations}

    # Every asserting source is read before any fill-only one. `effective` keeps
    # the first writer of a scalar, so a fill-only source read early would win a
    # field an asserting source was about to state -- the ordering is the
    # guarantee, not a property of where callers happen to append.
    ordered = sorted(sources, key=lambda row: row["source"] in FILL_ONLY_SOURCES)

    for source_row in ordered:
        payload = _lift_annotations(source_row["payload"])
        source = source_row["source"]
        fill_only = source in FILL_ONLY_SOURCES
        observed = _iso(source_row.get("observed"))
        if observed:
            source_timestamps[source] = max(observed, source_timestamps.get(source, ""))
        for field in PROJECTED_FIELDS:
            field_values = _values(payload.get(field))
            if field == "for_wikis" and dbnames:
                field_values = _canonical_wikis(field_values, dbnames)
            if not field_values:
                if source == SOURCE_OWNER_CURATION and field in payload:
                    evidence[field].append(_owner_clear_evidence(field, payload, source_row, observed))
                    _record_curation_overlay(field, payload, source, source_row, curation_overlays)
                continue
            field_entries = _field_evidence(field, field_values, source_row, source, observed)
            evidence[field].extend(field_entries)
            valid_values = [entry["value"] for entry in field_entries if entry.get("valid")]
            _record_curation_overlay(field, payload, source, source_row, curation_overlays)
            if not valid_values:
                continue
            if fill_only and _values(effective.get(field)):
                existing = _values(effective.get(field))
                if source != SOURCE_INFERENCE or field != "keywords" or len(existing) >= KEYWORD_FILL_FLOOR:
                    # Somebody already said something here. The value stays in
                    # `evidence` so the tool page can still show what was inferred.
                    continue
                merged = {_value_key(item): item for item in existing}
                for value in valid_values:
                    if len(merged) >= KEYWORD_FILL_CEILING:
                        break
                    merged.setdefault(_value_key(value), value)
                effective[field] = list(merged.values())
            elif field in LIST_FIELDS:
                merged = {_value_key(item): item for item in _values(effective.get(field))}
                for value in valid_values:
                    merged.setdefault(_value_key(value), value)
                effective[field] = list(merged.values())
            elif field not in effective:
                effective[field] = payload.get(field)

    # Approved local corrections are the only source allowed to replace an
    # existing canonical scalar. Invalid corrections remain evidence only.
    _apply_curation_overlay(effective, evidence, curations, SOURCE_CURATION)

    # Verified owner revisions are a distinct Evolved overlay. They replace
    # generated values without changing the canonical row or official Toolhub.
    _apply_curation_overlay(effective, evidence, owner_curations, SOURCE_OWNER_CURATION)

    validation: dict[str, dict[str, Any]] = {}
    for field, rows in evidence.items():
        current_values = {_value_key(item) for item in _values(effective.get(field))}
        for item in rows:
            item["effective"] = (
                item.get("valid", True)
                and not item.get("conflict", False)
                and ((item.get("cleared", False) and not current_values) or _value_key(item["value"]) in current_values)
            )
        effective_rows = [item for item in rows if item["effective"]]
        invalid_rows = [item for item in rows if not item.get("valid", True)]
        validation[field] = {
            "valid": bool(effective_rows) and not any(not item.get("valid", True) for item in effective_rows),
            "invalidEvidenceCount": len(invalid_rows),
            "state": "valid" if effective_rows else "missing",
        }
    return effective, dict(evidence), validation, source_timestamps


def _search_text(record: dict[str, Any]) -> str:
    parts = [record.get("name"), _localized_text(record.get("title")), _localized_text(record.get("description"))]
    parts.extend(_value_text(value) for field in LIST_FIELDS for value in _values(record.get(field)))
    return "\n".join(part for part in (_clean_text(value) for value in parts) if part).casefold()[:12000]


def _analyzer_facets(report: dict | None) -> list[tuple[str, str, str, int]]:
    """Return (field, value, label, confidence_basis_points) per detected signal.

    Pure so it can be exercised without a database. Duplicate values keep the
    highest confidence: the analyzer emits one finding per evidence source.

    Confidence convention: for detected facets, confidence_basis_points means
    DETECTION CERTAINTY (finding confidence x 10000), as opposed to the
    DECLARED facets where it means SOURCE AUTHORITY.
    """
    if not isinstance(report, dict):
        return []

    # Collect all findings, indexed by (field, value) for deduplication
    findings: dict[tuple[str, str], tuple[str, int]] = {}

    for report_section, facet_field in ANALYZER_FACET_FIELDS:
        section_data = report.get(report_section)
        if not isinstance(section_data, list):
            continue

        for entry in section_data:
            if not isinstance(entry, dict):
                continue

            raw_value = _clean_text(entry.get("value"))
            if not raw_value:
                continue

            # Sanitize value and label for valid UTF-8, casefold and truncate to 255
            value = raw_value.encode("utf-8", "ignore").decode("utf-8").casefold()[:255]

            # Label from finding's label else value, sanitized and truncated to 255
            label = (
                _clean_text(entry.get("label") or entry.get("value")).encode("utf-8", "ignore").decode("utf-8")[:255]
            )

            # Missing, unparseable, or non-finite confidence drops the finding:
            # tool_facets.py documents these rows as detection certainty, and a
            # finding the analyzer would not publish must not become queryable
            # with certainty 0 attached.
            try:
                confidence_float = float(entry.get("confidence"))
                if not math.isfinite(confidence_float):
                    continue
                confidence_float = max(0.0, min(1.0, confidence_float))
            except (TypeError, ValueError):
                continue

            confidence_basis_points = round(confidence_float * 10000)

            # Keep max confidence for (field, value)
            key = (facet_field, value)
            if key not in findings or findings[key][1] < confidence_basis_points:
                findings[key] = (label, confidence_basis_points)

    # Return as list of tuples
    return [
        (field, value, label, confidence_basis_points)
        for (field, value), (label, confidence_basis_points) in findings.items()
    ]


def _emit_analyzer_facets(
    s: Any,  # noqa: ANN401
    name: str,
    report: SourceAnalysisReport,
    now: datetime,
) -> None:
    """Emit analyzer-derived facets for one tool from its latest report.

    Wraps analyzer emission in its own savepoint so malformed reports
    cannot cost a tool its declared facets or fail the batch.
    """
    try:
        with s.begin_nested():
            facet_provenance = [
                {
                    "source": SOURCE_REPOSITORY,
                    "reportId": report.id,
                    "observed": _iso(report.reviewed_at or report.created_at),
                }
            ]
            for field, value, label, confidence_basis_points in _analyzer_facets(report.report):
                s.add(
                    CatalogFacetValue(
                        tool_name=name,
                        field=field,
                        value=value,
                        label=label,
                        provenance=facet_provenance,
                        confidence_basis_points=confidence_basis_points,
                        refreshed_at=now,
                    )
                )
            s.flush()
    except (SQLAlchemyError, TypeError, ValueError, OverflowError, ArithmeticError):
        # Malformed report must not cost the tool its declared facets or fail the batch.
        # OverflowError/ArithmeticError can be raised by round(x*10000) if confidence is extreme.
        _log.warning("Failed to emit analyzer facets for %s report %s", name, report.id)


def _replace_facets(s: Any, name: str, record: dict, provenance: dict, now: datetime) -> None:  # noqa: ANN401
    """Emit declared facets for the tool from the merged effective record.

    Analyzer facets are emitted separately via _emit_analyzer_facets.
    This separation allows containment: a malformed report cannot cost the tool
    its declared facets because emission failures roll back within a savepoint.
    """
    s.execute(delete(CatalogFacetValue).where(CatalogFacetValue.tool_name == name))

    # Emit declared facets from the effective merged record. Guard the
    # (tool_name, field, value) unique constraint here too: values reach this
    # point from several sources and a single case-variant pair would fail
    # the whole refresh batch with an IntegrityError.
    seen: set[tuple[str, str]] = set()
    for record_field, facet_field in FACET_FIELDS.items():
        for value in _values(record.get(record_field)):
            label = _clean_text(value)[:255]
            if not label or (facet_field, label.casefold()) in seen:
                continue
            seen.add((facet_field, label.casefold()))
            source_rows = [
                item
                for item in provenance.get(record_field, [])
                if _clean_text(item.get("value")).casefold() == label.casefold()
            ]
            s.add(
                CatalogFacetValue(
                    tool_name=name,
                    field=facet_field,
                    value=label.casefold(),
                    label=label,
                    provenance=source_rows,
                    confidence_basis_points=max(
                        (int(item.get("confidence", 0)) * 100 for item in source_rows), default=0
                    ),
                    refreshed_at=now,
                )
            )


def _preserve_url_checks(record: dict, validation: dict, previous: Any) -> dict:  # noqa: ANN401
    """Carry a probe result forward only while its effective URL is unchanged."""
    old = previous if isinstance(previous, dict) else {}
    for field in PROBED_URL_FIELDS:
        prior = old.get(field) if isinstance(old.get(field), dict) else {}
        value = _clean_text(record.get(field))
        if value and prior.get("checkedValue") == value:
            validation.setdefault(field, {}).update(
                {
                    key: prior[key]
                    for key in (
                        "checkedValue",
                        "reachable",
                        "statusCode",
                        "contentType",
                        "finalUrl",
                        "checkedAt",
                        "lastError",
                    )
                    if key in prior
                }
            )
    return validation


def _shapes_by_tool(s: Session, names: list[str]) -> dict[str, str]:
    """Say which of these tools are not standalone tools at all.

    One query for the batch, keyed on `ToolInference.tool_name`, which is the
    only place a catalogue name and a user-script page are stored together:
    `tool_name` slugs in Python and `user_script_pages` keeps no copy of it, so
    a query starting from the page could not be narrowed to this batch and
    would read all 166,399 of them per 500 tools.

    Starting from the inference row means a page nobody has asked the model
    about is not classified, and stays standalone. That is a real limit rather
    than an oversight -- it also withholds the two name-only judgments from
    those pages -- and it is the safe direction: the lane has read 83% of the
    corpus, and the cost of waiting for the rest is a checklist shown on a page
    that will stop showing one, not a checklist hidden from a maintainer.
    """
    rows = s.execute(
        select(ToolInference.tool_name, ToolInference.status, UserScriptPage.title)
        .join(UserScriptPage, ToolInference.page_id == UserScriptPage.id)
        .where(
            ToolInference.tool_name.in_(names),
            ToolInference.lane == LANE_USER_SCRIPT,
            UserScriptPage.deleted_at.is_(None),
        )
    ).all()
    return {name: tool_shape.classify(title, declined=status == INFERENCE_REJECTED) for name, status, title in rows}


def _mark_failures(names: list[str], error: BaseException) -> None:
    try:
        with db.session_scope() as s:
            for name in names:
                row = s.get(CatalogToolProjection, name) or CatalogToolProjection(tool_name=name)
                s.add(row)
                row.status = STATUS_ERROR
                row.attempts = (row.attempts or 0) + 1
                row.next_attempt_at = utcnow() + timedelta(hours=min(24, 2 ** min(row.attempts, 4)))
                row.last_error = _clean_text(error)[:1000]
    except SQLAlchemyError:
        pass


def _refresh_batch(names: list[str]) -> dict[str, int]:
    """Refresh a batch of tools' catalog projections.

    Per-batch row budget: with analyzer facets, inserts per batch include both
    declared and analyzer facets. Analyzer rows cap at ~120/tool (source_analyzer's
    MAX_FINDINGS_PER_BUCKET), so a 500-tool batch can insert ~60k analyzer rows
    plus declared facets in one transaction.
    """
    if not names:
        return {"requested": 0, "refreshed": 0, "changed": 0, "errors": 0}
    now = utcnow()
    changed = 0
    try:
        with db.session_scope() as s:
            # Fetch reports once per batch before the per-tool loop
            reports = _latest_reports(s, names)
            source_map = _sources_by_tool(s, names, reports)
            shapes = _shapes_by_tool(s, names)
            dbnames = wiki_registry.dbnames_by_spelling(s)
            for name in names:
                effective, provenance, validation, timestamps = _assemble(name, source_map.get(name, []), dbnames)
                row = s.get(CatalogToolProjection, name)
                if row is None:
                    row = CatalogToolProjection(tool_name=name)
                    s.add(row)
                validation = _preserve_url_checks(effective, validation, row.validation)
                if (
                    row.effective_record != effective
                    or row.provenance != provenance
                    or row.validation != validation
                    or row.shape != shapes.get(name, tool_shape.SHAPE_STANDALONE)
                    or row.projection_version != PROJECTION_VERSION
                ):
                    changed += 1
                row.effective_record = effective
                row.provenance = provenance
                row.validation = validation
                row.source_timestamps = timestamps
                row.search_text = _search_text(effective)
                row.shape = shapes.get(name, tool_shape.SHAPE_STANDALONE)
                row.projection_version = PROJECTION_VERSION
                row.status = STATUS_READY
                row.refreshed_at = now
                row.next_attempt_at = None
                row.attempts = 0
                row.last_error = None
                _replace_facets(s, name, effective, provenance, now)
                if report := reports.get(name):
                    _emit_analyzer_facets(s, name, report, now)
            # One dirty marker per batch, not one metadata round trip per tool.
            # The scheduled projection pass publishes the replacement aggregate
            # after the authoritative facet rows commit.
            catalog_facets.mark_dirty(s)
    except (SQLAlchemyError, TypeError, ValueError) as exc:
        _mark_failures(names, exc)
        return {"requested": len(names), "refreshed": 0, "changed": 0, "errors": len(names)}
    return {"requested": len(names), "refreshed": len(names), "changed": changed, "errors": 0}


def refresh_tool_names(tool_names: list[str]) -> dict[str, int]:
    names = list(dict.fromkeys(name for value in tool_names if (name := _clean_name(value))))
    summary = {"requested": len(names), "refreshed": 0, "changed": 0, "errors": 0}
    for offset in range(0, len(names), REFRESH_BATCH_TOOLS):
        batch = _refresh_batch(names[offset : offset + REFRESH_BATCH_TOOLS])
        for key in ("refreshed", "changed", "errors"):
            summary[key] += batch[key]
    return summary


def refresh_candidates(limit: int = MAX_REFRESH_TOOLS) -> dict[str, int]:
    bounded = max(1, min(MAX_REFRESH_TOOLS, int(limit or 1)))
    now = utcnow()
    with db.session_scope() as s:
        canonical = list(s.execute(select(CanonicalToolCache.tool_name)).scalars())
        # Five scalar columns, not whole rows: the candidate loop below reads
        # only these, but a projection row also carries four JSON blobs and
        # `search_text`, averaging ~10KB. Selecting the entity loaded all of it
        # -- 28,000 rows, ~285MB on the wire and several times that once MySQL
        # JSON is deserialized into dicts -- which OOM-killed the deploy's
        # migrate job before it printed a line. Row supports attribute access
        # by column name, so the loop reads the same way it always did.
        existing = {
            row.tool_name: row
            for row in s.execute(
                select(
                    CatalogToolProjection.tool_name,
                    CatalogToolProjection.projection_version,
                    CatalogToolProjection.status,
                    CatalogToolProjection.refreshed_at,
                    CatalogToolProjection.next_attempt_at,
                )
            )
        }
        # Fetch latest report timestamps to detect newly-analyzed tools (lightweight query)
        latest_report_times = _latest_report_times(s)
        analyzer_facet_tools = set(
            s.execute(
                select(CatalogFacetValue.tool_name)
                .where(CatalogFacetValue.field.in_(field for _, field in ANALYZER_FACET_FIELDS))
                .distinct()
            ).scalars()
        )
    candidates = []
    for name in canonical:
        row = existing.get(name)
        if row is not None and row.next_attempt_at is not None and row.next_attempt_at > now:
            continue
        if row is None or row.projection_version != PROJECTION_VERSION or row.status == STATUS_ERROR:
            candidates.append(name)
        elif (
            (report_timestamp := latest_report_times.get(name))
            and row.refreshed_at
            and report_timestamp > row.refreshed_at
            and report_timestamp <= now
        ):
            # Include tools whose latest report is newer than their projection,
            # but clamp to now() to avoid perpetual-candidate issue with future-dated reports.
            candidates.append(name)
        elif name in analyzer_facet_tools and name not in latest_report_times:
            # Serving analyzer facets with no approved report left behind them:
            # the report was rejected or reopened after projection. Re-project
            # so the moderated-away facets stop being served.
            candidates.append(name)
    names = sorted(candidates)[:bounded]
    summary = {"candidates": len(candidates), **refresh_tool_names(names)}
    catalog_facets.rebuild_global_payload()
    return summary


def projection_payload(name: str) -> dict[str, Any] | None:
    clean = _clean_name(name)
    if not clean:
        return None
    with db.session_scope() as s:
        row = s.get(CatalogToolProjection, clean)
        asset = s.get(ToolAssetCache, clean)
    if row is None or row.projection_version not in READABLE_PROJECTION_VERSIONS:
        return None
    return {
        "toolName": row.tool_name,
        "record": row.effective_record,
        # "" for a standalone tool. The tool page reads this to decide whether a
        # listing checklist is addressed to anybody; see `backend.tool_shape`.
        "shape": row.shape or "",
        "provenance": row.provenance,
        "validation": row.validation,
        "sourceTimestamps": row.source_timestamps,
        "projectionVersion": row.projection_version,
        "status": row.status,
        "refreshedAt": _iso(row.refreshed_at),
        "lastError": row.last_error or "",
        "asset": {
            "status": asset.status,
            "sourceUrl": asset.source_url,
            "source": asset.source_type,
            "contentType": asset.content_type,
            "checkedAt": _iso(asset.checked_at),
            "lastError": asset.last_error or "",
            "url": f"/v1/catalog/tools/{clean}/icon/" if asset.status == "ready" else "",
        }
        if asset is not None
        else {"status": "pending", "url": ""},
    }
