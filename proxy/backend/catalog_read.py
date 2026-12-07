# SPDX-License-Identifier: GPL-3.0-or-later
"""Request-safe reads from the local Toolhub catalog replica.

No function in this module performs network I/O.  Toolhub is consumed by the
scheduled synchronizers; web requests only query the last published local
generation or collection payloads already persisted by those jobs.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from sqlalchemy import func, select

from backend import activity_privacy, api_cache, catalog_facets, db, list_revisions, paging, skill_snapshots
from backend.canonical_tools import search_order, search_predicate
from backend.catalog_facets import STATUS_VALUES, selected_statuses, status_predicate
from backend.models import CanonicalToolCache, CatalogFacetValue, ToolCatalogSyncState, utcnow

if TYPE_CHECKING:
    from sqlalchemy.orm import Session
    from sqlalchemy.sql import Select

STATE_KEY = "official_catalog"
MAX_PAGE_SIZE = paging.MAX_PAGE_SIZE
MAX_PAGE_NUMBER = paging.MAX_PAGE_NUMBER
DEFAULT_PAGE_SIZE = 20
FACET_FIELDS = catalog_facets.FACET_FIELDS
MIN_FUZZY_TERM_LENGTH = 5
FUZZY_IDENTITY_RANK = 3
ARTIFACTS_PATH = "/v1/catalog/artifacts/"


def _int(value: Any, default: int, *, minimum: int = 1, maximum: int = MAX_PAGE_SIZE) -> int:  # noqa: ANN401
    try:
        return max(minimum, min(maximum, int(value)))
    except (TypeError, ValueError):
        return default


def _values(params: Any, key: str) -> list[str]:  # noqa: ANN401 - Flask MultiDict or ordinary mapping
    raw = params.getlist(key) if hasattr(params, "getlist") else params.get(key, [])
    values = raw if isinstance(raw, list | tuple) else [raw]
    return list(dict.fromkeys(str(value).strip().casefold() for value in values if str(value).strip()))


def replica_status(*, record_count: int | None = None) -> dict[str, Any]:
    """Return public freshness and atomic-generation metadata."""
    with db.session_scope() as session:
        state = session.get(ToolCatalogSyncState, STATE_KEY)
        count = (
            int(record_count)
            if record_count is not None
            else int(session.scalar(select(func.count()).select_from(CanonicalToolCache)) or 0)
        )
    last_success = state.last_success_at if state is not None else None
    age = max(0, int((utcnow() - last_success).total_seconds())) if last_success else None
    return {
        "source": "local_replica",
        "upstreamOnRequest": False,
        "status": state.status if state is not None else "unavailable",
        "recordCount": count,
        "generation": int(state.snapshot_generation or 0) if state is not None else 0,
        "lastSuccessAt": last_success.isoformat(timespec="seconds") + "Z" if last_success else "",
        "lastCompletedAt": state.last_completed_at.isoformat(timespec="seconds") + "Z"
        if state is not None and state.last_completed_at
        else "",
        "ageSeconds": age,
        "stale": age is None or age > 60 * 60,
        "lastError": state.last_error or "" if state is not None else "replica has not been synchronized",
    }


def include_archived(params: Any) -> bool:  # noqa: ANN401 - Flask MultiDict or mapping
    """Whether the reader has asked for archived tools as well as current ones.

    Off unless asked. The census files far more archived user scripts than live
    ones -- meta alone last reported 1,874 archived against 729 active -- so a
    default that included them would bury the tools somebody is looking for
    under the ones nobody loads.
    """
    return str(params.get("include_archived", "")).strip().casefold() in {"1", "true", "yes"}


def _filtered_statement(params: Any) -> Select[tuple[CanonicalToolCache]]:  # noqa: ANN401
    statement = (
        catalog_facets.complete_population() if include_archived(params) else catalog_facets.default_population()
    )
    predicate = search_predicate(params.get("q"))
    if predicate is not None:
        statement = statement.where(predicate)
    for public_field, stored_field in FACET_FIELDS.items():
        selected = _values(params, f"{public_field}__term")
        if not selected:
            continue
        matching = select(CatalogFacetValue.tool_name).where(
            CatalogFacetValue.field == stored_field,
            CatalogFacetValue.value.in_(selected),
        )
        statement = statement.where(CanonicalToolCache.tool_name.in_(matching))
    status = status_predicate(selected_statuses(params))
    if status is not None:
        statement = statement.where(status)
    return statement


def _facet_payload(session: Any, filtered: Any) -> dict[str, Any]:  # noqa: ANN401 - SQLAlchemy objects
    return catalog_facets.dynamic_payload(session, filtered)


def _departs_from_published_populations(params: Any) -> bool:  # noqa: ANN401 - Flask MultiDict or mapping
    """Whether this request narrows the catalog past any published aggregate.

    `include_archived` is deliberately absent. It chooses between the two
    populations the catalog publishes counts for rather than departing from
    both, and treating it as a departure is what made every archived-inclusive
    request count the whole catalog live -- 28.9s in production on 2026-09-02,
    on the widest population there is. Every other filter here narrows to a set
    no published aggregate describes, and serving a cached payload for one of
    those would label the page with counts for different tools.
    """
    if str(params.get("q") or "").strip():
        return True
    if selected_statuses(params) != STATUS_VALUES:
        return True
    return any(_values(params, f"{field}__term") for field in FACET_FIELDS)


def _has_catalog_filters(params: Any) -> bool:  # noqa: ANN401 - Flask MultiDict or mapping
    """Whether this request departs from the default catalog view.

    Wider than `_departs_from_published_populations` by exactly
    `include_archived`, because this answers a different question: whether the
    row count being reported is the whole local catalog, which is what decides
    the shape of the `replica` block.
    """
    return _departs_from_published_populations(params) or include_archived(params)


def _include_facets(params: Any) -> bool:  # noqa: ANN401 - Flask MultiDict or mapping
    return str(params.get("include_facets", "true")).strip().casefold() not in {"0", "false", "no"}


def _facets_for(session: Any, filtered: Any, params: Any) -> dict[str, Any]:  # noqa: ANN401
    if not _departs_from_published_populations(params):
        cached = catalog_facets.cached_global_payload(session, include_archived=include_archived(params))
        if cached is not None:
            return cached
    return _facet_payload(session, filtered)


def _related_artifacts(session: Session, tool_names: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not tool_names:
        return {}
    by_tool: dict[str, list[dict[str, Any]]] = {name: [] for name in tool_names}
    for artifact in skill_snapshots.public_artifacts(session, tool_names=by_tool.keys()):
        for name in artifact["tool_names"]:
            if name in by_tool:
                by_tool[name].append(artifact)
    return by_tool


def _with_related_artifacts(record: dict[str, Any], related: list[dict[str, Any]]) -> dict[str, Any]:
    result = dict(record)
    # This field is reserved for references from the local review store.
    result.pop("related_artifacts", None)
    if related:
        result["related_artifacts"] = related
    return result


def search_payload(params: Any) -> dict[str, Any]:  # noqa: ANN401 - Flask MultiDict or mapping
    """Return a Toolhub-compatible, filtered and paginated local search page."""
    # Bounded because this is a SQL OFFSET over the ordered canonical table, so
    # the cost tracks the page number rather than the page size.
    page = _int(params.get("page"), 1, maximum=MAX_PAGE_NUMBER)
    page_size = _int(params.get("page_size"), DEFAULT_PAGE_SIZE)
    filtered = _filtered_statement(params)
    ordering = str(params.get("ordering") or "")
    if ordering == "name":
        ordered = filtered.order_by(CanonicalToolCache.tool_name.asc())
    elif ordering == "-modified_date":
        ordered = filtered.order_by(CanonicalToolCache.modified_at_sort.desc(), CanonicalToolCache.tool_name.asc())
    elif ordering == "modified_date":
        ordered = filtered.order_by(CanonicalToolCache.modified_at_sort.asc(), CanonicalToolCache.tool_name.asc())
    else:
        # Toolhub's own default and its `-score` spelling: best match first
        # when there is a query, and by name -- the only order that means
        # anything -- when there is not.
        ordered = filtered.order_by(*search_order(str(params.get("q") or "")))
    compact = str(params.get("view") or "").strip().casefold() == "card"
    with db.session_scope() as session:
        total_statement = filtered.with_only_columns(func.count(CanonicalToolCache.tool_name)).order_by(None)
        total = int(session.scalar(total_statement) or 0)
        result_column = CanonicalToolCache.card_record if compact else CanonicalToolCache.record
        rows = list(
            session.execute(
                ordered.with_only_columns(CanonicalToolCache.tool_name, result_column)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        related = _related_artifacts(session, [name for name, _ in rows])
        facets = _facets_for(session, filtered, params) if _include_facets(params) else {}
    query = {key: value for key, value in params.items() if key not in {"page", "include_facets", "view"}}
    next_url = None
    previous_url = None
    if page * page_size < total:
        next_url = f"/v1/catalog/search/tools/?{urlencode({**query, 'page': page + 1})}"
    if page > 1:
        previous_url = f"/v1/catalog/search/tools/?{urlencode({**query, 'page': page - 1})}"
    return {
        "count": total,
        "next": next_url,
        "previous": previous_url,
        "results": [
            _with_related_artifacts(record, related[name]) if record is not None else None for name, record in rows
        ],
        "facets": facets,
        "canonical": True,
        "replica": replica_status(record_count=total) if not _has_catalog_filters(params) else replica_status(),
    }


def facet_search_payload(params: Any) -> dict[str, Any]:  # noqa: ANN401 - Flask MultiDict or mapping
    """Return exact facets independently so card first paint never waits for aggregation."""
    filtered = _filtered_statement(params)
    with db.session_scope() as session:
        facets = _facets_for(session, filtered, params)
    return {"facets": facets, "canonical": True}


def tool_payload(name: str) -> dict[str, Any] | None:
    with db.session_scope() as session:
        row = session.get(CanonicalToolCache, str(name or "").strip())
        if row is None or not isinstance(row.record, dict):
            return None
        return _with_related_artifacts(row.record, _related_artifacts(session, [row.tool_name])[row.tool_name])


def related_artifacts_for_tool(name: str) -> list[dict[str, Any]]:
    """Return the reviewed snapshot relationships for an exact tool name."""
    with db.session_scope() as session:
        return _related_artifacts(session, [name])[name]


def _artifact_fields(artifact: dict[str, Any]) -> dict[str, str]:
    evolved = artifact["evolved"]
    frontmatter = evolved["skill"]["frontmatter"]
    return {
        "artifact_type": evolved["artifact_type"],
        "source": evolved["source"]["id"],
        "license": str(frontmatter.get("license", "")),
        "compatibility": str(frontmatter.get("compatibility", "")),
    }


def _within_one_edit(left: str, right: str) -> bool:
    """Compare identifier tokens with one insertion, deletion, or substitution."""
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) > len(right):
        left, right = right, left
    for index, character in enumerate(left):
        if character != right[index]:
            left_suffix = index + 1 if len(left) == len(right) else index
            return left[left_suffix:] == right[index + 1 :]
    return True


def _artifact_rank(artifact: dict[str, Any], terms: list[str]) -> int | None:
    if not terms:
        return 0
    evolved = artifact["evolved"]
    skill = evolved["skill"]
    source = evolved["source"]
    frontmatter = skill["frontmatter"]
    name = artifact["name"].casefold()
    author_names = (
        value
        for author in evolved.get("authors", [])
        for field in ("display", "wiki_username", "github_login")
        if (value := author.get(field))
    )
    identities = " ".join((name, source["id"], source["repository"], skill["root"], *author_names)).casefold()
    text = " ".join((artifact["description"], *map(str, frontmatter.values()))).casefold()
    if name == " ".join(terms):
        return 0
    if all(term in identities for term in terms):
        return 1
    if all(term in identities or term in text for term in terms):
        return 2
    tokens = set(re.findall(r"[^\W_]+", identities))
    missing = (term for term in terms if term not in identities and term not in text)
    if all(
        len(term) >= MIN_FUZZY_TERM_LENGTH and any(_within_one_edit(term, token) for token in tokens)
        for term in missing
    ):
        return FUZZY_IDENTITY_RANK
    return None


def _suggest_author_handle(query: str, matches: list[tuple]) -> str | None:
    """Offer one source-backed spelling when the entire query matched only approximately."""
    if len(query) < MIN_FUZZY_TERM_LENGTH or not matches or matches[0][0] != FUZZY_IDENTITY_RANK:
        return None
    handles = {
        handle
        for _, _, _, artifact in matches
        for author in artifact["evolved"].get("authors", [])
        if (handle := author.get("github_login")) and _within_one_edit(query, handle.casefold())
    }
    return handles.pop() if len(handles) == 1 else None


def artifact_search_payload(params: Any) -> dict[str, Any]:  # noqa: ANN401 - Flask MultiDict or mapping
    """Find public typed artifact snapshots independently of canonical Toolhub records."""
    page = _int(params.get("page"), 1, maximum=MAX_PAGE_NUMBER)
    page_size = _int(params.get("page_size"), DEFAULT_PAGE_SIZE)
    query = params.get("q", "").strip()
    tool = params.get("tool", "").strip()
    filters = {
        field: str(value).strip().casefold()
        for field in ("artifact_type", "source", "license", "compatibility")
        if (value := params.get(field))
    }
    matches = []
    terms = query.casefold().split()
    with db.session_scope() as session:
        for artifact in skill_snapshots.public_artifacts(session, tool_names=[tool] if tool else None):
            fields = _artifact_fields(artifact)
            if any(fields[field].casefold() != expected for field, expected in filters.items()):
                continue
            rank = _artifact_rank(artifact, terms)
            if rank is not None:
                matches.append((rank, artifact["name"].casefold(), artifact["evolved"]["artifact_id"], artifact))
    matches.sort(key=lambda match: match[:3])
    start = (page - 1) * page_size
    end = start + page_size
    link_params = {**filters, "q": query, "tool": tool, "page_size": page_size}
    link_query = urlencode({key: value for key, value in link_params.items() if value})
    return {
        "count": len(matches),
        "suggested_author": _suggest_author_handle(query.casefold(), matches),
        "next": f"{ARTIFACTS_PATH}?{link_query}&page={page + 1}" if end < len(matches) else None,
        "previous": f"{ARTIFACTS_PATH}?{link_query}&page={page - 1}" if page > 1 else None,
        "results": [artifact for _, _, _, artifact in matches[start:end]],
    }


def artifact_payload(artifact_id: str) -> dict[str, Any] | None:
    """Resolve one public artifact by exact identity, without fetching its source."""
    with db.session_scope() as session:
        return next(
            (
                artifact
                for artifact in skill_snapshots.public_artifacts(session)
                if artifact["evolved"]["artifact_id"] == artifact_id
            ),
            None,
        )


def home_payload() -> dict[str, Any]:
    status = replica_status()
    return {
        "total_tools": status["recordCount"],
        "last_crawl_time": status["lastSuccessAt"],
        "last_crawl_changed": 0,
        "replica": status,
    }


def _cached_rows(path: str) -> list[dict[str, Any]]:
    """Merge locally persisted collection pages, newest copy winning."""
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for response in api_cache.responses_for_path(path):
        try:
            payload = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        candidates = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(candidates, list):
            continue
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            identity = str(candidate.get("id") or candidate.get("name") or candidate.get("content_id") or "")
            if not identity:
                identity = json.dumps(candidate, sort_keys=True, default=str)
            if identity in seen:
                continue
            seen.add(identity)
            rows.append(candidate)
    return rows


def collection_payload(path: str, params: Any, *, include_replica: bool = True) -> dict[str, Any]:  # noqa: ANN401
    rows = _cached_rows(path)
    if path == "/api/lists/" and str(params.get("featured") or "").casefold() == "true":
        rows = [row for row in rows if row.get("featured") is True]
    list_activity_available: bool | None = None
    if path == "/api/recent/":
        # Filtered before paging so `count` and `next` describe the rows a
        # reader may actually see. The replica mirrors upstream verbatim, and
        # upstream reports revisions for unpublished lists and for every user's
        # favorites list.
        published = published_list_ids()
        rows = activity_privacy.public_activity_rows(rows, published)
        # An empty allowlist means the replica has not synchronized any list
        # yet, so *every* upstream list revision failed closed. Readers are told
        # that much and no more: naming the withheld rows would itself disclose
        # that an unpublished list changed.
        list_activity_available = bool(published)
        # Collapsed before paging, for the same reason as the filter above: a
        # page of thirty must hold thirty rows a reader can tell apart, not
        # thirty revisions of one list that read as the same line repeated.
        rows = list_revisions.group_list_activity(rows)
    page = _int(params.get("page"), 1, maximum=MAX_PAGE_NUMBER)
    page_size = _int(params.get("page_size"), DEFAULT_PAGE_SIZE)
    offset = (page - 1) * page_size
    selected = rows[offset : offset + page_size]
    if path == "/api/recent/":
        # After slicing, so the lookup covers one page of rows rather than the
        # whole replica.
        selected = list_revisions.attach_tool_changes(selected)
    payload = {
        "count": len(rows),
        "next": f"/v1/catalog/{path.removeprefix('/api/')}?page={page + 1}&page_size={page_size}"
        if offset + page_size < len(rows)
        else None,
        "previous": f"/v1/catalog/{path.removeprefix('/api/')}?page={page - 1}&page_size={page_size}"
        if page > 1
        else None,
        "results": selected,
    }
    if list_activity_available is not None:
        payload["listActivityAvailable"] = list_activity_available
    if include_replica:
        payload["replica"] = replica_status()
    return payload


def replica_rows(path: str) -> list[dict[str, Any]]:
    """Return every locally persisted row for one collection.

    The scheduled jobs read the replica through this rather than through
    `collection_payload`, which pages and enriches for a reader.
    """
    return _cached_rows(path)


def list_payload(list_id: str) -> dict[str, Any] | None:
    clean = str(list_id or "").strip()
    return next((row for row in _cached_rows("/api/lists/") if str(row.get("id")) == clean), None)


def cached_payload(url: str) -> tuple[bytes, str, int] | None:
    cached = api_cache.get_local(url)
    return (cached.body, cached.content_type, cached.status) if cached is not None else None


def published_list_ids() -> frozenset[str]:
    """Return the replica ids of lists Toolhub serves to anonymous readers.

    Only the published collection is synchronized, so a private list is simply
    absent here.  Activity feeds treat that absence as "not public" rather than
    "unknown", which is what keeps an unpublished list's title and owner out of
    the shared feeds.  Per-user favorites lists are excluded explicitly too:
    Toolhub keeps them unpublished, and one leaking into the replica must not
    turn into a public record of what somebody favorited.
    """
    ids = {
        str(row.get("id") or "").strip()
        for row in _cached_rows("/api/lists/")
        if row.get("published") is not False and row.get("favorites") is not True
    }
    return frozenset(ids - {""})
