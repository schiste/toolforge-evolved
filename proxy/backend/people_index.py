# SPDX-License-Identifier: GPL-3.0-or-later
"""Canonical Evolved people, relationship evidence, and public projections.

Toolhub remains authoritative for catalog records. This module records where a
fact came from, resolves identities, and materializes a local public view; none
of those rows grant or replace upstream Toolhub permissions.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import UTC, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy import and_, func, or_, select

from backend import paging, people_policy
from backend.models import (
    ActivityRow,
    CanonicalToolCache,
    CatalogCuration,
    CatalogFacetValue,
    CatalogToolProjection,
    Person,
    PersonActivitySummary,
    PersonIdentifier,
    PersonProfile,
    PersonReconciliationMapping,
    SourceAnalysisReport,
    ToolAssetCache,
    ToolOverlay,
    ToolPersonRelationship,
    ToolRecord,
    ToolRelationshipEvidence,
    ToolSummaryCache,
    UnresolvedAttributionEvidence,
    User,
    utcnow,
)
from backend.sync import (
    AUTHOR_CLAIM_FAILED,
    AUTHOR_CLAIM_STALE,
    AUTHOR_CLAIM_UNVERIFIED,
    AUTHOR_CLAIM_VERIFIED,
    PERSON_REL_AUTHOR,
    PERSON_REL_CATALOG_ACTOR,  # noqa: F401 - compatibility export for people_directory callers
    PUBLIC_PERSON_REL_VALUES,
    REVIEW_APPROVED,
    SOURCE_LOCAL,
    SYNC_OFFICIAL,
)

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.orm import Session

IDENTIFIER_STABLE = "stable_id"
IDENTIFIER_HANDLE = "handle"
NS_TOOLHUB_USER_ID = "toolhub_user_id"
NS_WIKIMEDIA_GLOBAL_USER_ID = "wikimedia_global_user_id"
NS_TOOLFORGE_UID_NUMBER = "toolforge_uid_number"
NS_TOOLHUB_USERNAME = "toolhub_username"
# Public Developer-account name (LDAP ``cn``), not the Unix shell login.
NS_TOOLFORGE_USERNAME = "toolforge_username"
NS_TOOLFORGE_SHELL_USERNAME = "toolforge_shell_username"
NS_WIKI_USERNAME = "wiki_username"
# A Phabricator real name, which Toolsadmin copies into the catalog's author
# field. Unlike every namespace above it this is a *name*, not a handle: it is
# a matching key only and is deliberately absent from the public handle list.
NS_PHABRICATOR_REAL_NAME = "phabricator_real_name"
PUBLIC_ROLES = PUBLIC_PERSON_REL_VALUES
PUBLIC_HANDLE_NAMESPACES = (
    NS_TOOLHUB_USERNAME,
    NS_TOOLFORGE_USERNAME,
    NS_TOOLFORGE_SHELL_USERNAME,
    NS_WIKI_USERNAME,
)
TRUSTED_PUBLIC_HANDLE_SOURCES = (
    "evolved_author_claim",
    "toolhub_oauth",
    "toolhub_author_metadata",
    "toolforge_toolsadmin",
    "wikimedia_toolforge_bridge",
)
RECENT_ACTIVITY_DAYS = 90
ACTIVITY_STALE_DAYS = 1
ACTIVE_CONTRIBUTION_DAYS = 30
QUIET_CONTRIBUTION_DAYS = 180
PERSON_SLUG_STEM_LENGTH = 72
PERSON_SLUG_SUFFIX_LENGTHS = (4, 6, 8, 12, 32)


@dataclass(frozen=True)
class PeopleDirectoryQuery:
    """Validated directory query passed from the HTTP boundary."""

    query: str = ""
    page: int = 1
    page_size: int = 24
    role: str = ""
    verification: str = ""
    activity: str = ""
    project: str = ""
    ordering: str = "relevance"
    contributor: bool = False
    public_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class UnresolvedAttributionQuery:
    """Search parameters for labels that do not identify a public person."""

    query: str = ""
    page: int = 1
    page_size: int = 10
    role: str = ""
    project: str = ""
    tool_name: str = ""


@dataclass(frozen=True)
class PersonToolPage:
    """Bounded tool page embedded in one public profile response."""

    page: int = 1
    page_size: int = 24


def _clean(value: Any, limit: int = 255) -> str:  # noqa: ANN401 - upstream values are untrusted
    return str(value or "").strip()[:limit]


def _person_slug_stem(display_name: str) -> str:
    """Return a readable, Unicode-safe URL stem for one display name."""
    normalized = unicodedata.normalize("NFKC", _clean(display_name)).casefold()
    characters: list[str] = []
    pending_separator = False
    for character in normalized:
        if character.isalnum():
            if pending_separator and characters:
                characters.append("-")
            characters.append(character)
            pending_separator = False
        else:
            pending_separator = True
    return "".join(characters).strip("-")[:PERSON_SLUG_STEM_LENGTH].rstrip("-") or "person"


def person_slug_candidates(display_name: str, public_id: str) -> tuple[str, ...]:
    """Build deterministic candidates, extending the opaque suffix on collision."""
    stem = _person_slug_stem(display_name)
    opaque = "".join(character for character in _clean(public_id, 64).casefold() if character.isalnum())
    if not opaque:
        opaque = hashlib.sha256(_clean(public_id, 255).encode()).hexdigest()
    suffixes = [opaque[-length:] for length in PERSON_SLUG_SUFFIX_LENGTHS if len(opaque) >= length]
    if not suffixes:
        suffixes = [opaque]
    candidates = []
    for suffix in dict.fromkeys(suffixes):
        candidate_stem = stem[: 95 - len(suffix)].rstrip("-") or "person"
        candidates.append(f"{candidate_stem}-{suffix}")
    return tuple(candidates)


def ensure_person_public_slug(s: Session, person: Person) -> str:
    """Assign one immutable canonical slug, extending its suffix if necessary."""
    existing = _clean(person.public_slug, 96)
    if existing:
        return existing
    if not person.public_id:
        person.public_id = str(uuid4())
    for candidate in person_slug_candidates(person.display_name, person.public_id):
        statement = select(Person.id).where(func.lower(Person.public_slug) == candidate.casefold())
        if person.id is not None:
            statement = statement.where(Person.id != person.id)
        if s.scalar(statement) is None:
            person.public_slug = candidate
            return candidate
    # A unique public UUID makes this effectively unreachable, but retaining a
    # longer digest keeps slug creation total even for manually imported IDs.
    digest = hashlib.sha256(person.public_id.encode()).hexdigest()[:32]
    candidate_stem = _person_slug_stem(person.display_name)[:63].rstrip("-") or "person"
    person.public_slug = f"{candidate_stem}-{digest}"
    return person.public_slug


def canonical_person_slug(person: Person) -> str:
    """Read the persisted slug, with a deterministic compatibility fallback."""
    return _clean(person.public_slug, 96) or person_slug_candidates(person.display_name, person.public_id)[0]


def _normalized(value: Any) -> str:  # noqa: ANN401 - upstream values are untrusted
    return _clean(value).casefold()


def _handle_key(value: Any) -> str:  # noqa: ANN401 - upstream values are untrusted
    """Compare names without the separators our sources spell differently.

    One person reaches us under several spellings of a single name: LDAP holds
    ``lokal-profil`` where the wiki holds ``Lokal_Profil``, and Toolsadmin
    writes the Phabricator real name ``Bryan Davis`` for the account whose
    every handle reads ``BryanDavis``. Keeping only alphanumerics folds those
    spellings into one key. It does not loosen anything else: two names that
    differ by a letter still differ here, so this widens which spellings of
    one name match, never which names do.
    """
    normalized = unicodedata.normalize("NFKC", _clean(value)).casefold()
    return "".join(character for character in normalized if character.isalnum())


def _iso(value: datetime | None) -> str:
    """Serialize stored UTC timestamps without exposing database details."""
    if value is None:
        return ""
    normalized = value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo is not None else value
    return normalized.isoformat(timespec="seconds") + "Z"


def _current_relationship_clause(*, checked_at: datetime) -> Any:  # noqa: ANN401 - SQL expression
    """Keep only relationships supported by evidence that is current now."""
    return and_(
        ToolPersonRelationship.verification_status.in_((AUTHOR_CLAIM_VERIFIED, AUTHOR_CLAIM_UNVERIFIED)),
        or_(
            ToolPersonRelationship.expires_at.is_(None),
            ToolPersonRelationship.expires_at > checked_at,
        ),
    )


def _current_unresolved_clause(*, checked_at: datetime) -> Any:  # noqa: ANN401 - SQL expression
    """Keep audit-only attribution rows out of every public projection."""
    return and_(
        UnresolvedAttributionEvidence.withdrawn_at.is_(None),
        UnresolvedAttributionEvidence.verification_status.in_((AUTHOR_CLAIM_VERIFIED, AUTHOR_CLAIM_UNVERIFIED)),
        or_(
            UnresolvedAttributionEvidence.expires_at.is_(None),
            UnresolvedAttributionEvidence.expires_at > checked_at,
        ),
    )


def public_relationship_payload(
    person: Person,
    relationship: ToolPersonRelationship,
    supporting: list[ToolRelationshipEvidence],
) -> dict[str, Any]:
    """Project one relationship and its public-safe provenance."""
    return {
        "type": relationship.relationship_type,
        "status": relationship.verification_status,
        "confidence": relationship.confidence,
        "evidenceCount": relationship.evidence_count,
        "toolhubCanonical": relationship.toolhub_canonical,
        "evidence": [
            {
                "source": row.source,
                "method": row.method,
                "observedName": row.observed_name,
                "status": row.verification_status,
                "confidence": row.confidence,
                "available": bool(row.evidence_url),
                "identityBasis": person.identity_quality,
                "relationshipBasis": people_policy.relationship_basis(
                    relationship.relationship_type,
                    row.method,
                ),
                "checkedAt": _iso(row.checked_at),
                "expiresAt": _iso(row.expires_at),
            }
            for row in supporting
        ],
    }


def _unique_public_handle_owners(
    s: Session,
    normalized_labels: set[str],
) -> dict[str, int]:
    """Resolve exact current handles only when one public person owns them."""
    if not normalized_labels:
        return {}
    rows = list(
        s.execute(
            select(PersonIdentifier.normalized_value, PersonIdentifier.person_id).where(
                PersonIdentifier.namespace.in_(PUBLIC_HANDLE_NAMESPACES),
                PersonIdentifier.normalized_value.in_(normalized_labels),
                PersonIdentifier.is_current.is_(True),
            )
        ).all()
    )
    public_ids = public_identity_ids(s, {person_id for _, person_id in rows})
    owners: dict[str, set[int]] = {}
    for label, person_id in rows:
        if person_id in public_ids:
            owners.setdefault(label, set()).add(person_id)
    return {label: next(iter(person_ids)) for label, person_ids in owners.items() if len(person_ids) == 1}


def _current_candidate_attributions(
    s: Session,
    *,
    tool_name: str = "",
    person_ids: set[int] | None = None,
    checked_at: datetime | None = None,
) -> list[tuple[UnresolvedAttributionEvidence, int]]:
    """Bind current raw labels to unique handles for public display only.

    The unresolved rows remain the audit source of truth. Returning an owner id
    here neither creates an identity mapping nor promotes the relationship to
    verified; it only lets every current surface use one canonical person URL.
    """
    now = checked_at or utcnow()
    labels_for_people: set[str] | None = None
    if person_ids is not None:
        identifier_rows = list(
            s.execute(
                select(PersonIdentifier.normalized_value).where(
                    PersonIdentifier.person_id.in_(person_ids or {-1}),
                    PersonIdentifier.namespace.in_(PUBLIC_HANDLE_NAMESPACES),
                    PersonIdentifier.is_current.is_(True),
                )
            ).scalars()
        )
        labels_for_people = set(identifier_rows)
        if not labels_for_people:
            return []
    statement = select(UnresolvedAttributionEvidence).where(
        _current_unresolved_clause(checked_at=now),
        UnresolvedAttributionEvidence.relationship_type.in_(PUBLIC_ROLES),
    )
    if tool_name:
        statement = statement.where(UnresolvedAttributionEvidence.tool_name == tool_name)
    if labels_for_people is not None:
        statement = statement.where(UnresolvedAttributionEvidence.normalized_label.in_(labels_for_people))
    rows = list(s.execute(statement).scalars())
    owners = _unique_public_handle_owners(s, {row.normalized_label for row in rows})
    return [
        (row, owners[row.normalized_label])
        for row in rows
        if row.normalized_label in owners and (person_ids is None or owners[row.normalized_label] in person_ids)
    ]


def _candidate_relationship_payload(
    person: Person,
    relationship_type: str,
    supporting: list[UnresolvedAttributionEvidence],
) -> dict[str, Any]:
    """Project an exact-handle candidate without upgrading its trust."""
    confidence = min(60, max((row.confidence for row in supporting), default=0))
    return {
        "type": relationship_type,
        "status": AUTHOR_CLAIM_UNVERIFIED,
        "confidence": confidence,
        "evidenceCount": len(supporting),
        "toolhubCanonical": False,
        "candidateOnly": True,
        "evidence": [
            {
                "source": row.source,
                "method": row.method,
                "observedName": row.observed_label,
                "status": AUTHOR_CLAIM_UNVERIFIED,
                "confidence": min(60, row.confidence),
                "available": False,
                "identityBasis": person.identity_quality,
                "relationshipBasis": "exact_current_handle_attribution",
                "checkedAt": _iso(row.checked_at),
                "expiresAt": _iso(row.expires_at),
            }
            for row in supporting
        ],
    }


def _canonical_key(  # noqa: PLR0911, PLR0913 - explicit identifiers define precedence
    *,
    toolhub_user_id: str = "",
    wikimedia_global_user_id: str = "",
    toolforge_uid_number: str = "",
    toolhub_username: str = "",
    toolforge_username: str = "",
    wiki_username: str = "",
    display: str = "",
    display_scope: str = "",
) -> str:
    if clean_id := _clean(toolhub_user_id, 64):
        return f"toolhub-id:{clean_id}"
    if clean_global_id := _clean(wikimedia_global_user_id, 64):
        return f"wikimedia-global-id:{clean_global_id}"
    if clean_toolforge_id := _clean(toolforge_uid_number, 64):
        return f"toolforge-uid-number:{clean_toolforge_id}"
    if clean_username := _normalized(toolhub_username):
        return f"toolhub:{clean_username}"
    if clean_toolforge := _normalized(toolforge_username):
        return f"toolforge:{clean_toolforge}"
    if clean_wiki := _normalized(wiki_username):
        return f"wiki:{clean_wiki}"
    display_key = _normalized(display)
    if display_scope:
        scope_hash = hashlib.sha256(_clean(display_scope, 2000).encode()).hexdigest()[:20]
        return f"display:{display_key}:{scope_hash}"
    return f"display:{display_key}"


def _identifier_spec(namespace: str) -> tuple[str, bool]:
    stable_namespaces = {NS_TOOLHUB_USER_ID, NS_WIKIMEDIA_GLOBAL_USER_ID, NS_TOOLFORGE_UID_NUMBER}
    return (IDENTIFIER_STABLE, True) if namespace in stable_namespaces else (IDENTIFIER_HANDLE, False)


def _identifier_person(s: Session, namespace: str, value: str) -> Person | None:
    normalized = _normalized(value)
    if not normalized:
        return None
    identifier = s.execute(
        select(PersonIdentifier).where(
            PersonIdentifier.namespace == namespace,
            PersonIdentifier.normalized_value == normalized,
            PersonIdentifier.is_current.is_(True),
        )
    ).scalar_one_or_none()
    return s.get(Person, identifier.person_id) if identifier is not None else None


def _upsert_identifier(  # noqa: PLR0913 - explicit identity provenance fields
    s: Session,
    person: Person,
    *,
    namespace: str,
    value: str,
    source: str,
    checked_at: datetime | None = None,
    authoritative_reassignment: bool = False,
) -> PersonIdentifier | None:
    clean_value = _clean(value)
    if not clean_value:
        return None
    normalized = _normalized(clean_value)
    row = s.execute(
        select(PersonIdentifier).where(
            PersonIdentifier.namespace == namespace,
            PersonIdentifier.normalized_value == normalized,
        )
    ).scalar_one_or_none()
    kind, intrinsically_verified = _identifier_spec(namespace)
    now = checked_at or utcnow()
    created = row is None
    if created:
        row = PersonIdentifier(
            person_id=person.id,
            namespace=namespace,
            value=clean_value,
            normalized_value=normalized,
            identifier_kind=kind,
            source=source,
            verified_at=now if intrinsically_verified else None,
        )
        s.add(row)
    elif row.person_id != person.id:
        if not authoritative_reassignment or kind == IDENTIFIER_STABLE:
            # Stable identifier collisions require audited reconciliation.
            # Handles move only when a stable Toolhub id proves their current
            # owner; unverified source observations never move identity data.
            return row
        row.person_id = person.id
    row.value = clean_value
    row.identifier_kind = kind
    if source and (
        row.identifier_kind == IDENTIFIER_STABLE
        or row.source not in TRUSTED_PUBLIC_HANDLE_SOURCES
        or source in TRUSTED_PUBLIC_HANDLE_SOURCES
    ):
        # A canonical metadata refresh must not downgrade a handle previously
        # established by OAuth, Toolsadmin, or the stable identity bridge.
        row.source = source
    row.is_current = True
    row.retired_at = None
    # Both flags above are set before the guard reads the row: they are data,
    # and a pass that flips one must carry a fresh timestamp with it.
    _stamp_identifier_if_changed(s, row, now, created=created)
    return row


def _retire_superseded_handles(  # noqa: PLR0913 - each namespace retires independently
    s: Session,
    person: Person,
    *,
    toolhub_username: str,
    toolforge_username: str,
    wiki_username: str,
    retired_at: datetime,
) -> None:
    """Retire mutable handles superseded by a stable Toolhub identity."""
    for namespace, current_value in (
        (NS_TOOLHUB_USERNAME, toolhub_username),
        (NS_TOOLFORGE_USERNAME, toolforge_username),
        (NS_WIKI_USERNAME, wiki_username),
    ):
        current_normalized = _normalized(current_value)
        if not current_normalized:
            continue
        old_handles = s.execute(
            select(PersonIdentifier).where(
                PersonIdentifier.person_id == person.id,
                PersonIdentifier.namespace == namespace,
                PersonIdentifier.is_current.is_(True),
                PersonIdentifier.normalized_value != current_normalized,
            )
        ).scalars()
        for old_handle in old_handles:
            old_handle.is_current = False
            old_handle.retired_at = retired_at
            old_handle.updated_at = retired_at


def ensure_person(  # noqa: PLR0913 - source adapters provide independent identifiers
    s: Session,
    *,
    display_name: str = "",
    toolhub_user_id: str = "",
    wikimedia_global_user_id: str = "",
    toolforge_uid_number: str = "",
    toolhub_username: str = "",
    toolforge_username: str = "",
    wiki_username: str = "",
    source: str = SOURCE_LOCAL,
    checked_at: datetime | None = None,
    display_scope: str = "",
) -> Person:
    """Resolve or create a person from strongest to weakest identity evidence."""
    # An immutable id is authoritative: a mutable handle owned by somebody
    # else must move to the stable identity, never select and merge that owner.
    stable_candidates = [
        _identifier_person(s, NS_TOOLHUB_USER_ID, toolhub_user_id),
        _identifier_person(s, NS_WIKIMEDIA_GLOBAL_USER_ID, wikimedia_global_user_id),
        _identifier_person(s, NS_TOOLFORGE_UID_NUMBER, toolforge_uid_number),
    ]
    candidates = (
        stable_candidates
        if _clean(toolhub_user_id, 64) or _clean(wikimedia_global_user_id, 64) or _clean(toolforge_uid_number, 64)
        else [
            _identifier_person(s, NS_TOOLHUB_USERNAME, toolhub_username),
            _identifier_person(s, NS_TOOLFORGE_USERNAME, toolforge_username),
            _identifier_person(s, NS_WIKI_USERNAME, wiki_username),
        ]
    )
    person = next((candidate for candidate in candidates if candidate is not None), None)
    created = False
    display = _clean(display_name or toolhub_username or toolforge_username or wiki_username)
    if person is None:
        key = _canonical_key(
            toolhub_user_id=toolhub_user_id,
            wikimedia_global_user_id=wikimedia_global_user_id,
            toolforge_uid_number=toolforge_uid_number,
            toolhub_username=toolhub_username,
            toolforge_username=toolforge_username,
            wiki_username=wiki_username,
            display=display,
            display_scope=display_scope,
        )
        person = s.execute(select(Person).where(Person.canonical_key == key)).scalar_one_or_none()
    has_identity_evidence = bool(
        _clean(toolhub_user_id, 64)
        or _clean(wikimedia_global_user_id, 64)
        or _clean(toolforge_uid_number, 64)
        or _clean(toolhub_username)
        or _clean(toolforge_username)
        or _clean(wiki_username)
    )
    if person is None and display and not display_scope and not has_identity_evidence:
        matches = list(
            s.execute(
                select(Person).where(
                    func.lower(Person.display_name) == display.casefold(),
                    Person.identity_quality == "display_name",
                )
            ).scalars()
        )
        person = matches[0] if len(matches) == 1 else None
    if person is None:
        person = Person(
            canonical_key=_canonical_key(
                toolhub_user_id=toolhub_user_id,
                wikimedia_global_user_id=wikimedia_global_user_id,
                toolforge_uid_number=toolforge_uid_number,
                toolhub_username=toolhub_username,
                toolforge_username=toolforge_username,
                wiki_username=wiki_username,
                display=display,
                display_scope=display_scope,
            ),
            public_id=str(uuid4()),
            display_name=display,
            identity_quality="stable"
            if toolhub_user_id or wikimedia_global_user_id or toolforge_uid_number
            else ("handle" if toolhub_username or toolforge_username or wiki_username else "display_name"),
        )
        ensure_person_public_slug(s, person)
        s.add(person)
        s.flush()
        created = True
    if display and (not person.display_name or person.identity_quality == "display_name"):
        person.display_name = display
    if toolhub_user_id or wikimedia_global_user_id or toolforge_uid_number:
        person.identity_quality = "stable"
        person.canonical_key = _canonical_key(
            toolhub_user_id=toolhub_user_id,
            wikimedia_global_user_id=wikimedia_global_user_id,
            toolforge_uid_number=toolforge_uid_number,
        )
    elif person.identity_quality == "display_name" and (toolhub_username or toolforge_username or wiki_username):
        person.identity_quality = "handle"
    ensure_person_public_slug(s, person)
    _stamp_person_if_changed(s, person, checked_at or utcnow(), created=created)
    s.flush()
    if toolhub_user_id or wikimedia_global_user_id or toolforge_uid_number:
        _retire_superseded_handles(
            s,
            person,
            toolhub_username=toolhub_username,
            toolforge_username=toolforge_username,
            wiki_username=wiki_username,
            retired_at=checked_at or utcnow(),
        )
    for namespace, value in (
        (NS_TOOLHUB_USER_ID, toolhub_user_id),
        (NS_WIKIMEDIA_GLOBAL_USER_ID, wikimedia_global_user_id),
        (NS_TOOLFORGE_UID_NUMBER, toolforge_uid_number),
        (NS_TOOLHUB_USERNAME, toolhub_username),
        (NS_TOOLFORGE_USERNAME, toolforge_username),
        (NS_WIKI_USERNAME, wiki_username),
    ):
        _upsert_identifier(
            s,
            person,
            namespace=namespace,
            value=value,
            source=source,
            checked_at=checked_at,
            authoritative_reassignment=bool(
                (toolhub_user_id or wikimedia_global_user_id or toolforge_uid_number)
                and namespace not in {NS_TOOLHUB_USER_ID, NS_WIKIMEDIA_GLOBAL_USER_ID, NS_TOOLFORGE_UID_NUMBER}
            ),
        )
    s.flush()
    return person


def _stamp_person_if_changed(s: Session, person: Person, when: datetime, *, created: bool = False) -> None:
    """Restamp a person only when the row itself actually moved.

    Confirming that a person is unchanged is the common case -- every pass over
    the identity graph re-derives the same display name and quality for people
    nobody has touched -- and writing `updated_at` anyway takes a row lock on
    the busiest table in the schema for a value no query reads. The 2026-08-21
    deploy migration died of exactly that: `UPDATE people SET updated_at=...
    WHERE people.id = 26368` waited out its lock timeout against the running
    workers, and the statement's own shape, one timestamp and no data, is proof
    there was nothing to write. A newly created person is stamped regardless,
    because a row the caller has just built has no prior value to compare.
    """
    if created or s.is_modified(person, include_collections=False):
        person.updated_at = when


def _stamp_identifier_if_changed(s: Session, row: PersonIdentifier, when: datetime, *, created: bool = False) -> None:
    """Restamp an identifier only when the row itself actually moved.

    The defect `_stamp_person_if_changed` describes, one table over and missed
    when that one was fixed. `person_identifiers` is re-derived by every pass
    over the identity graph and rewritten by `people-reconcile-incremental`
    every minute, so confirming an unchanged identifier is overwhelmingly the
    common case, and stamping it anyway takes a row lock on that table to store
    a value nothing reads: no query selects `last_seen_at`, and the only code
    that consults it, `_restate_identifiers` in `migrate.py`, tests it for NULL.

    The 2026-08-24 deploy died of it. `UPDATE person_identifiers SET
    last_seen_at=..., updated_at=... WHERE person_identifiers.id = 14078`
    waited out its lock timeout against the reconcile job and aborted
    `_backfill_people_identity` before the webservice was restarted, leaving
    the host pulled but serving the previous build. Two timestamps and no data
    is again the proof there was nothing to write.

    A row the caller has just built is stamped regardless: it has no prior
    value to compare, and `is_modified` reports pending instances as unchanged.
    """
    if created or s.is_modified(row, include_collections=False):
        row.last_seen_at = when
        row.updated_at = when


def ensure_official_account_person(
    s: Session,
    *,
    toolhub_user_id: str,
    username: str,
    wikimedia_global_user_id: str = "",
    checked_at: datetime | None = None,
) -> Person | None:
    """Materialize a public account identity unless its stable ids conflict."""
    toolhub_owner = _identifier_person(s, NS_TOOLHUB_USER_ID, toolhub_user_id)
    wikimedia_owner = _identifier_person(s, NS_WIKIMEDIA_GLOBAL_USER_ID, wikimedia_global_user_id)
    if toolhub_owner is not None and wikimedia_owner is not None and toolhub_owner.id != wikimedia_owner.id:
        return None
    person = ensure_person(
        s,
        display_name=username,
        toolhub_user_id=toolhub_user_id,
        wikimedia_global_user_id=wikimedia_global_user_id,
        toolhub_username=username,
        source="toolhub_public_account",
        checked_at=checked_at,
    )
    person.display_name = _clean(username)
    _stamp_person_if_changed(s, person, checked_at or utcnow())
    return person


def link_user(s: Session, user: User) -> Person:
    """Link an OAuth account to a person using Toolhub's immutable user id."""
    person = ensure_person(
        s,
        display_name=user.username,
        toolhub_user_id=user.wm_sub,
        wikimedia_global_user_id=user.wikimedia_global_user_id or "",
        toolhub_username=user.username,
        source="toolhub_oauth",
    )
    person.display_name = user.username
    _stamp_person_if_changed(s, person, utcnow())
    user.person_id = person.id
    return person


def attach_verified_external_account(  # noqa: PLR0913 - provider identifiers and provenance stay explicit
    s: Session,
    person: Person,
    *,
    stable_namespace: str,
    stable_id: str,
    handle_namespace: str = "",
    handle: str = "",
    additional_handles: tuple[tuple[str, str], ...] = (),
    source: str,
    checked_at: datetime | None = None,
) -> bool:
    """Attach one proven provider account without merging conflicting people."""
    clean_stable = _clean(stable_id, 64)
    if not clean_stable or stable_namespace not in {
        NS_TOOLHUB_USER_ID,
        NS_WIKIMEDIA_GLOBAL_USER_ID,
        NS_TOOLFORGE_UID_NUMBER,
    }:
        return False
    owner = _identifier_person(s, stable_namespace, clean_stable)
    if owner is not None and owner.id != person.id:
        return False
    now = checked_at or utcnow()
    _upsert_identifier(
        s,
        person,
        namespace=stable_namespace,
        value=clean_stable,
        source=source,
        checked_at=now,
    )
    for namespace, value in ((handle_namespace, handle), *additional_handles):
        if not namespace or not value:
            continue
        normalized = _normalized(value)
        superseded = s.execute(
            select(PersonIdentifier).where(
                PersonIdentifier.person_id == person.id,
                PersonIdentifier.namespace == namespace,
                PersonIdentifier.is_current.is_(True),
                PersonIdentifier.normalized_value != normalized,
            )
        ).scalars()
        for old_handle in superseded:
            old_handle.is_current = False
            old_handle.retired_at = now
            old_handle.updated_at = now
        _upsert_identifier(
            s,
            person,
            namespace=namespace,
            value=value,
            source=source,
            checked_at=now,
            authoritative_reassignment=True,
        )
    person.identity_quality = "stable"
    person.updated_at = now
    s.flush()
    return True


def person_for_identifier(s: Session, namespace: str, value: str) -> Person | None:
    """Return the person a current identifier points at, or None."""
    return _identifier_person(s, namespace, value)


def handle_owner_ids(s: Session, value: str) -> set[int]:
    """Return the people who currently hold one value as a public handle.

    Deliberately excludes ``NS_PHABRICATOR_REAL_NAME``: this answers "is this
    string already somebody's handle", which is what makes a real name
    dangerous to record. Counting real names here would make every second
    sweep see its own prior write as a conflict.
    """
    normalized = _normalized(value)
    if not normalized:
        return set()
    return {
        row[0]
        for row in s.execute(
            select(PersonIdentifier.person_id).where(
                PersonIdentifier.is_current.is_(True),
                PersonIdentifier.namespace.in_(PUBLIC_HANDLE_NAMESPACES),
                PersonIdentifier.normalized_value == normalized,
            )
        ).all()
    }


def record_phabricator_real_name(
    s: Session,
    person: Person,
    *,
    real_name: str,
    source: str,
    checked_at: datetime | None = None,
) -> PersonIdentifier | None:
    """Record one policy-approved real name as a matching key for a person.

    Reassignment is never authoritative here. A real name that already points
    somewhere else is left alone rather than moved, because nothing about a
    name proves which of two people currently owns it -- only the stable
    Toolforge and Toolhub ids may move identity data.

    A collision returns ``None`` rather than the row that blocked it, so a
    caller cannot read a refusal as a successful record. ``people_policy``
    already refuses to offer a name that more than one account carries, so
    reaching here means the two sweeps disagreed and the earlier writer keeps
    the name until a stable identifier says otherwise.
    """
    row = _upsert_identifier(
        s,
        person,
        namespace=NS_PHABRICATOR_REAL_NAME,
        value=real_name,
        source=source,
        checked_at=checked_at,
    )
    return None if row is not None and row.person_id != person.id else row


def retire_phabricator_real_names(s: Session, person: Person, *, keep: str, checked_at: datetime | None = None) -> int:
    """Withdraw every real name for a person other than the current one.

    Real names change -- marriage, transition, romanization, a corrected
    spelling -- and a superseded one must stop matching labels, so this
    retires rather than accumulates.
    """
    now = checked_at or utcnow()
    keep_normalized = _normalized(keep)
    retired = 0
    for row in s.execute(
        select(PersonIdentifier).where(
            PersonIdentifier.person_id == person.id,
            PersonIdentifier.namespace == NS_PHABRICATOR_REAL_NAME,
            PersonIdentifier.is_current.is_(True),
        )
    ).scalars():
        if row.normalized_value == keep_normalized:
            continue
        row.is_current = False
        row.retired_at = now
        row.updated_at = now
        retired += 1
    return retired


def corroborated_handle_person(s: Session, *, tool_name: str, display_name: str, source: str) -> Person | None:
    """Resolve a bare label only when an independent edge already ties it here.

    Most catalog author values are free text, so a label matching a handle
    proves nothing on its own: anyone can type any name. What makes it
    evidence is corroboration — the same person already holds a verified,
    independently sourced relationship to this exact tool, whether from
    Toolforge membership, a signed feed, or a control challenge.

    Both halves must hold, and both are deliberately narrow. The corroborating
    edge must come from another source, so this can never confirm itself on a
    rerun. The label must name exactly one publishable person, so an ambiguous
    or retired handle resolves nothing.

    Which people that uniqueness test ranges over is the whole design. It asks
    for one match among the people this tool's own independent evidence already
    named, not one match among every person we know. Scoping it that way is
    stricter about what counts as proof and less defeatable by coincidence: a
    handle two strangers share used to resolve nothing anywhere, even on the
    one tool where only one of them holds a verified edge, because a person
    elsewhere in the catalog could veto it. The tie is now broken by who
    demonstrably holds this tool, which is evidence, rather than by whether the
    name happens to be globally unowned, which is not. Nothing is admitted that
    the same-tool edge did not already establish.

    A Phabricator real name counts as a matching key here because Toolsadmin
    writes it into the catalog's author field, which makes it the only bridge
    to labels no handle namespace can reach. It is admitted on exactly the
    same terms as a handle rather than easier ones: ``people_policy``
    already refused any name more than one account carries before it could be
    recorded, and the independent same-tool edge below still decides whether
    anything is linked.

    This is the canonical-catalog counterpart of the anchoring that source
    attestation already applies to indexed feeds.
    """
    key = _handle_key(display_name)
    if not key:
        return None
    candidates = {
        row[0]
        for row in s.execute(
            select(ToolRelationshipEvidence.person_id).where(
                ToolRelationshipEvidence.tool_name == _clean(tool_name),
                ToolRelationshipEvidence.verification_status == AUTHOR_CLAIM_VERIFIED,
                ToolRelationshipEvidence.withdrawn_at.is_(None),
                ToolRelationshipEvidence.source != source,
            )
        ).all()
    }
    if not candidates:
        return None
    # Handles are stored under the exact normalizer, so the separator-insensitive
    # comparison happens here rather than in SQL. Reading the rows out is cheap
    # precisely because the candidate set is one tool's people, not the table.
    matched = {
        person_id
        for person_id, value in s.execute(
            select(PersonIdentifier.person_id, PersonIdentifier.value).where(
                PersonIdentifier.person_id.in_(candidates),
                PersonIdentifier.is_current.is_(True),
                PersonIdentifier.identifier_kind == IDENTIFIER_HANDLE,
                PersonIdentifier.namespace.in_(
                    (NS_WIKI_USERNAME, NS_TOOLFORGE_USERNAME, NS_TOOLHUB_USERNAME, NS_PHABRICATOR_REAL_NAME)
                ),
            )
        ).all()
        if _handle_key(value) == key
    }
    if len(matched) != 1 or not public_identity_ids(s, matched):
        return None
    return s.get(Person, next(iter(matched)))


def _store_unresolved_observation(  # noqa: PLR0913 - source evidence fields stay explicit
    s: Session,
    *,
    tool_name: str,
    source: str,
    role: str,
    method: str,
    evidence_key: str,
    display_name: str,
    observation: dict[str, Any],
    now: datetime,
) -> None:
    row = s.execute(
        select(UnresolvedAttributionEvidence).where(
            UnresolvedAttributionEvidence.tool_name == tool_name,
            UnresolvedAttributionEvidence.normalized_label == display_name.casefold(),
            UnresolvedAttributionEvidence.relationship_type == role,
            UnresolvedAttributionEvidence.source == source,
            UnresolvedAttributionEvidence.method == method,
            UnresolvedAttributionEvidence.evidence_key == evidence_key,
        )
    ).scalar_one_or_none()
    if row is None:
        row = UnresolvedAttributionEvidence(
            tool_name=tool_name,
            normalized_label=display_name.casefold(),
            relationship_type=role,
            source=source,
            method=method,
            evidence_key=evidence_key,
            first_seen_at=observation.get("first_seen_at") or now,
        )
        s.add(row)
    row.observed_label = display_name
    row.verification_status = _clean(observation.get("verification_status"), 32) or AUTHOR_CLAIM_UNVERIFIED
    row.confidence = int(observation.get("confidence") or 0)
    row.toolhub_canonical = bool(observation.get("toolhub_canonical"))
    row.evidence_url = observation.get("evidence_url")
    row.evidence_payload = observation.get("evidence_payload")
    row.checked_at = observation.get("checked_at") or now
    row.expires_at = observation.get("expires_at")
    row.withdrawn_at = None
    row.last_error = observation.get("last_error")
    row.updated_at = now


def _upsert_relationship_evidence(  # noqa: PLR0913 - source evidence fields stay explicit
    s: Session,
    *,
    tool_name: str,
    person_id: int,
    role: str,
    source: str,
    method: str,
    evidence_key: str,
    observation: dict[str, Any],
    identity_decision: people_policy.IdentityDecision,
    now: datetime,
) -> ToolRelationshipEvidence:
    """Write one observation onto its evidence row, creating it if needed.

    Shared by live ingest and by backlog re-evaluation so the two paths cannot
    drift into recording the same observation differently.

    Writes only when something actually differs. The defect
    `_stamp_identifier_if_changed` describes, a third table over: this row is
    re-derived by every pass and rewritten by `people-reconcile-incremental`
    every minute, and confirming an unchanged observation is overwhelmingly the
    common case. Assigning the columns unconditionally marked the instance dirty
    and issued an UPDATE that took a row lock to store the values already there.
    `tool_relationship_evidence` is written by six jobs, and errno 1205 -- lock
    wait timeout -- had failed runs 179 times across ten of them by 2026-09-03,
    72 in maintainer-backfill alone.

    `checked_at` is included in the suppression rather than stamped anyway, and
    that is a deliberate change of meaning: it now records when the observation
    last *changed*, not when it was last confirmed. Two ORDER BY clauses in this
    module rank supporting evidence by it, so an unchanged row now sorts below a
    recently changed one, and `checkedAt` in the relationship payload may lag.
    Nothing filters or expires on it -- `expires_at` carries that -- so the cost
    is ordering and display, paid to stop the writes. Stamping it on every pass
    is what made a no-op write unavoidable, so keeping it would have kept the
    lock.
    """
    row = s.execute(
        select(ToolRelationshipEvidence).where(
            ToolRelationshipEvidence.tool_name == tool_name,
            ToolRelationshipEvidence.person_id == person_id,
            ToolRelationshipEvidence.relationship_type == role,
            ToolRelationshipEvidence.source == source,
            ToolRelationshipEvidence.method == method,
            ToolRelationshipEvidence.evidence_key == evidence_key,
        )
    ).scalar_one_or_none()
    created = row is None
    if row is None:
        row = ToolRelationshipEvidence(
            tool_name=tool_name,
            person_id=person_id,
            relationship_type=role,
            source=source,
            method=method,
            evidence_key=evidence_key,
            first_seen_at=observation.get("first_seen_at") or now,
        )
        s.add(row)
    raw_payload = observation.get("evidence_payload")
    evidence_payload = dict(raw_payload) if isinstance(raw_payload, dict) else {}
    evidence_payload["identityResolution"] = {
        "action": identity_decision.action,
        "reason": identity_decision.reason,
    }
    observed = {
        "verification_status": _clean(observation.get("verification_status"), 32) or AUTHOR_CLAIM_UNVERIFIED,
        "observed_name": _clean(observation.get("display_name")),
        "confidence": max(0, min(100, int(observation.get("confidence") or 0))),
        "toolhub_canonical": bool(observation.get("toolhub_canonical")),
        "evidence_url": _clean(observation.get("evidence_url"), 2000) or None,
        "evidence_payload": evidence_payload,
        "expires_at": observation.get("expires_at"),
        "withdrawn_at": None,
        "last_error": _clean(observation.get("last_error"), 2000) or None,
    }
    changed = created
    for field, value in observed.items():
        if getattr(row, field) != value:
            setattr(row, field, value)
            changed = True
    if changed:
        row.checked_at = observation.get("checked_at") or now
        row.updated_at = now
    return row


def promote_unresolved_attribution(
    s: Session,
    row: UnresolvedAttributionEvidence,
) -> ToolRelationshipEvidence | None:
    """Re-run corroboration for one stored unresolved observation.

    An observation reaches ``UnresolvedAttributionEvidence`` only when it
    carried no identifier of its own and corroboration failed at the time. Its
    stored columns are therefore the whole observation, and replaying it needs
    no identifier fields: the only outcome that can change is corroboration,
    which depends on evidence recorded elsewhere on the same tool. That is what
    makes the backlog re-evaluable rather than merely re-ingestible, and why
    every identity input below is fixed at false.

    Returns the promoted evidence row, or ``None`` when the observation still
    resolves to nobody and must stay in the backlog.
    """
    display_name = _clean(row.observed_label)
    if not display_name:
        return None
    person = corroborated_handle_person(
        s,
        tool_name=row.tool_name,
        display_name=display_name,
        source=row.source,
    )
    if person is None:
        return None
    now = utcnow()
    evidence = _upsert_relationship_evidence(
        s,
        tool_name=row.tool_name,
        person_id=person.id,
        role=row.relationship_type,
        source=row.source,
        method=row.method,
        evidence_key=row.evidence_key,
        observation={
            "display_name": display_name,
            "verification_status": row.verification_status,
            "confidence": row.confidence,
            "toolhub_canonical": row.toolhub_canonical,
            "evidence_url": row.evidence_url,
            "evidence_payload": row.evidence_payload,
            "first_seen_at": row.first_seen_at,
            "checked_at": row.checked_at,
            "expires_at": row.expires_at,
            "last_error": row.last_error,
        },
        identity_decision=people_policy.decide_identity_link(corroborated_handle=True),
        now=now,
    )
    row.withdrawn_at = now
    row.updated_at = now
    return evidence


def replace_source_evidence(
    s: Session,
    tool_name: str,
    source: str,
    observations: list[dict[str, Any]],
) -> list[ToolRelationshipEvidence]:
    """Replace one source's observations and resolve the affected tool."""
    clean_tool = _clean(tool_name)
    now = utcnow()
    existing = list(
        s.execute(
            select(ToolRelationshipEvidence).where(
                ToolRelationshipEvidence.tool_name == clean_tool,
                ToolRelationshipEvidence.source == source,
                ToolRelationshipEvidence.withdrawn_at.is_(None),
            )
        ).scalars()
    )
    for row in existing:
        row.withdrawn_at = now
        row.updated_at = now
    unresolved_existing = list(
        s.execute(
            select(UnresolvedAttributionEvidence).where(
                UnresolvedAttributionEvidence.tool_name == clean_tool,
                UnresolvedAttributionEvidence.source == source,
                UnresolvedAttributionEvidence.withdrawn_at.is_(None),
            )
        ).scalars()
    )
    for row in unresolved_existing:
        row.withdrawn_at = now
        row.updated_at = now
    rows = []
    for observation in observations:
        role = _clean(observation.get("relationship_type"), 32) or PERSON_REL_AUTHOR
        method = _clean(observation.get("method"), 64)
        evidence_key = _clean(observation.get("evidence_key"), 255)
        display_name = _clean(observation.get("display_name"))
        has_identity = bool(
            _clean(observation.get("toolhub_user_id"), 64)
            or _clean(observation.get("wikimedia_global_user_id"), 64)
            or _clean(observation.get("toolforge_uid_number"), 64)
            or _clean(observation.get("toolhub_username"))
            or _clean(observation.get("toolforge_username"))
            or _clean(observation.get("wiki_username"))
            or observation.get("authenticated_claim")
        )
        corroborated = (
            corroborated_handle_person(s, tool_name=clean_tool, display_name=display_name, source=source)
            if not has_identity and display_name
            else None
        )
        if not has_identity and corroborated is None:
            if not display_name:
                continue
            _store_unresolved_observation(
                s,
                tool_name=clean_tool,
                source=source,
                role=role,
                method=method,
                evidence_key=evidence_key,
                display_name=display_name,
                observation=observation,
                now=now,
            )
            continue
        display_scope = f"{clean_tool}\x1f{source}\x1f{role}\x1f{method}\x1f{evidence_key}"
        person = corroborated or ensure_person(
            s,
            display_name=display_name,
            toolhub_user_id=_clean(observation.get("toolhub_user_id"), 64),
            wikimedia_global_user_id=_clean(observation.get("wikimedia_global_user_id"), 64),
            toolforge_uid_number=_clean(observation.get("toolforge_uid_number"), 64),
            toolhub_username=_clean(observation.get("toolhub_username")),
            toolforge_username=_clean(observation.get("toolforge_username")),
            wiki_username=_clean(observation.get("wiki_username")),
            source=source,
            checked_at=observation.get("checked_at"),
            display_scope=display_scope,
        )
        identity_decision = people_policy.decide_identity_link(
            same_stable_identifier=bool(
                _clean(observation.get("toolhub_user_id"), 64)
                or _clean(observation.get("wikimedia_global_user_id"), 64)
            ),
            structured_handle=bool(
                _clean(observation.get("toolhub_username"))
                or _clean(observation.get("toolforge_username"))
                or _clean(observation.get("wiki_username"))
            ),
            authenticated_claim=bool(observation.get("authenticated_claim")),
            corroborated_handle=corroborated is not None,
        )
        rows.append(
            _upsert_relationship_evidence(
                s,
                tool_name=clean_tool,
                person_id=person.id,
                role=role,
                source=source,
                method=method,
                evidence_key=evidence_key,
                observation=observation,
                identity_decision=identity_decision,
                now=now,
            )
        )
    s.flush()
    resolve_tool_relationships(s, clean_tool)
    summary = s.get(ToolSummaryCache, clean_tool)
    if summary is not None:
        s.delete(summary)
    return rows


def _resolved_status(evidence: list[ToolRelationshipEvidence]) -> str:
    now = utcnow()
    current = [row for row in evidence if row.expires_at is None or row.expires_at > now]
    statuses = {row.verification_status for row in current}
    if AUTHOR_CLAIM_VERIFIED in statuses:
        return AUTHOR_CLAIM_VERIFIED
    if current:
        return AUTHOR_CLAIM_UNVERIFIED if AUTHOR_CLAIM_UNVERIFIED in statuses else AUTHOR_CLAIM_FAILED
    return AUTHOR_CLAIM_STALE


# Every column this collapse derives from evidence. Comparing them across a pass
# is how an edge that moved is told from one that did not.
_RESOLVED_COLUMNS = (
    "verification_status",
    "confidence",
    "evidence_count",
    "toolhub_canonical",
    "expires_at",
    "verified_at",
)


def _resolution_snapshot(row: ToolPersonRelationship) -> tuple[Any, ...]:
    """Capture one edge's derived columns, so a pass can see whether it changed."""
    return tuple(getattr(row, column) for column in _RESOLVED_COLUMNS)


def _apply_resolution(
    row: ToolPersonRelationship,
    supporting: list[ToolRelationshipEvidence],
    *,
    now: datetime,
    fresh: bool,
) -> None:
    """Collapse one person/tool/role's evidence onto its row, restamping on change.

    Restamping unconditionally made every pass issue an UPDATE for every edge of
    the tool, setting two timestamps and no data at all. Concurrent jobs then
    queued on each other for those writes: twelve lock-wait timeouts in
    maintainer-backfill between 2026-08-13 and 2026-08-21, every one of them on
    a statement that set ``resolved_at`` and ``updated_at`` and nothing else --
    the same shape as the person_activity_summaries deadlock, one table over.

    Nothing outside this module reads ``resolved_at``, so the timestamp costs a
    row lock to record something no reader can observe. Writing it only when the
    collapse produced a different answer is also what both column names claim,
    and leaves an edge whose evidence has not moved untouched.
    """
    before = None if fresh else _resolution_snapshot(row)
    resolved_status = _resolved_status(supporting)
    if resolved_status == AUTHOR_CLAIM_VERIFIED and (
        row.verification_status != AUTHOR_CLAIM_VERIFIED or row.verified_at is None
    ):
        row.verified_at = now
    elif resolved_status != AUTHOR_CLAIM_VERIFIED:
        row.verified_at = None
    row.verification_status = resolved_status
    row.confidence = max(item.confidence for item in supporting)
    row.evidence_count = len(supporting)
    row.toolhub_canonical = any(item.toolhub_canonical for item in supporting)
    expiries = [item.expires_at for item in supporting if item.expires_at is not None]
    row.expires_at = None if len(expiries) != len(supporting) else max(expiries)
    if fresh or _resolution_snapshot(row) != before:
        row.resolved_at = now
        row.updated_at = now


def resolve_tool_relationships(s: Session, tool_name: str) -> list[ToolPersonRelationship]:
    """Collapse active evidence into one current row per person/tool/role."""
    clean_tool = _clean(tool_name)
    evidence = list(
        s.execute(
            select(ToolRelationshipEvidence).where(
                ToolRelationshipEvidence.tool_name == clean_tool,
                ToolRelationshipEvidence.withdrawn_at.is_(None),
            )
        ).scalars()
    )
    grouped: dict[tuple[int, str], list[ToolRelationshipEvidence]] = {}
    for row in evidence:
        grouped.setdefault((row.person_id, row.relationship_type), []).append(row)
    current_rows = list(
        s.execute(select(ToolPersonRelationship).where(ToolPersonRelationship.tool_name == clean_tool)).scalars()
    )
    current = {(row.person_id, row.relationship_type): row for row in current_rows}
    affected_person_ids = {row.person_id for row in current_rows}
    for key, row in current.items():
        if key not in grouped:
            s.delete(row)
    now = utcnow()
    resolved = []
    for (person_id, role), supporting in grouped.items():
        row = current.get((person_id, role))
        fresh = row is None
        if fresh:
            row = ToolPersonRelationship(tool_name=clean_tool, person_id=person_id, relationship_type=role)
            s.add(row)
        _apply_resolution(row, supporting, now=now, fresh=fresh)
        resolved.append(row)
    s.flush()
    affected_person_ids.update(row.person_id for row in resolved)
    refresh_activity_summaries(s, person_ids=affected_person_ids)
    return resolved


def retire_tool_relationships(s: Session, tool_name: str) -> int:
    """Withdraw current evidence and public edges after canonical retirement.

    Evidence rows remain available for audit/history; their withdrawal time is
    the lifecycle boundary that prevents a deleted tool from being published.
    """
    clean_tool = _clean(tool_name)
    now = utcnow()
    evidence = list(
        s.execute(
            select(ToolRelationshipEvidence).where(
                ToolRelationshipEvidence.tool_name == clean_tool,
                ToolRelationshipEvidence.withdrawn_at.is_(None),
            )
        ).scalars()
    )
    unresolved = list(
        s.execute(
            select(UnresolvedAttributionEvidence).where(
                UnresolvedAttributionEvidence.tool_name == clean_tool,
                UnresolvedAttributionEvidence.withdrawn_at.is_(None),
            )
        ).scalars()
    )
    relationships = list(
        s.execute(select(ToolPersonRelationship).where(ToolPersonRelationship.tool_name == clean_tool)).scalars()
    )
    affected_person_ids = {row.person_id for row in relationships}
    for row in [*evidence, *unresolved]:
        row.withdrawn_at = now
        row.updated_at = now
    for row in relationships:
        s.delete(row)
    s.flush()
    refresh_activity_summaries(s, person_ids=affected_person_ids)
    return len(relationships)


def _contribution_dates(s: Session, user_id: int) -> list[datetime]:
    """Return dates of public, substantive Evolved contributions only."""
    queries = (
        select(ToolRecord.modified_at).where(
            ToolRecord.user_id == user_id,
            ToolRecord.visibility == "public",
            ToolRecord.review_status == REVIEW_APPROVED,
            ToolRecord.deleted_at.is_(None),
        ),
        select(CatalogCuration.modified_at).where(
            CatalogCuration.created_by_user_id == user_id,
            CatalogCuration.review_status == REVIEW_APPROVED,
            CatalogCuration.deleted_at.is_(None),
        ),
        select(ToolOverlay.modified_at).where(
            ToolOverlay.user_id == user_id,
            ToolOverlay.review_status == REVIEW_APPROVED,
            ToolOverlay.deleted_at.is_(None),
        ),
        select(SourceAnalysisReport.reviewed_at).where(
            SourceAnalysisReport.user_id == user_id,
            SourceAnalysisReport.review_status == REVIEW_APPROVED,
        ),
        select(ActivityRow.created_at).where(
            ActivityRow.user_id == user_id,
            ActivityRow.kind == "revisions",
            ActivityRow.official_status == SYNC_OFFICIAL,
            ActivityRow.object_type != "favorite",
        ),
    )
    dates: list[datetime] = []
    for query in queries:
        dates.extend(value for (value,) in s.execute(query).all() if value is not None)
    return dates


def _activity_summary_values(
    relationships: list[ToolPersonRelationship],
    dates: list[datetime],
    *,
    now: datetime,
    recent_after: datetime,
) -> dict[str, Any]:
    """Derive the stored summary columns from one person's public evidence."""
    last_contribution_at = max(dates) if dates else None
    age = (now - last_contribution_at).days if last_contribution_at else None
    return {
        "related_tool_count": len({item.tool_name for item in relationships}),
        "verified_tool_count": len(
            {item.tool_name for item in relationships if item.verification_status == AUTHOR_CLAIM_VERIFIED}
        ),
        "contribution_count": len(dates),
        "recent_contribution_count": sum(date >= recent_after for date in dates),
        "last_contribution_at": last_contribution_at,
        "activity_status": (
            "active"
            if age is not None and age <= ACTIVE_CONTRIBUTION_DAYS
            else ("quiet" if age is not None and age <= QUIET_CONTRIBUTION_DAYS else "unknown")
        ),
    }


def refresh_activity_summaries(s: Session, *, person_ids: set[int] | None = None) -> list[PersonActivitySummary]:
    """Refresh public contribution summaries, never private account activity."""
    ids = person_ids
    if ids is None:
        ids = {row[0] for row in s.execute(select(Person.id)).all()}
    if not ids:
        return []
    now = utcnow()
    recent_after = now - timedelta(days=RECENT_ACTIVITY_DAYS)
    summaries = []
    # Read the whole loop with autoflush suspended. Otherwise each SELECT below
    # flushes the summary rows dirtied by earlier iterations, so a single
    # transaction interleaves write locks on person_activity_summaries with
    # reads of users and person_tool_relationships. Two jobs doing that
    # concurrently hold one table while reaching for the other, which is the
    # deadlock cycle MySQL kept reporting. Withholding the writes lets them
    # flush together, in person_id order, after the reads are done.
    with s.no_autoflush:
        for person_id in sorted(ids):
            users = list(s.execute(select(User).where(User.person_id == person_id)).scalars())
            dates = [date for user in users for date in _contribution_dates(s, user.id)]
            relationships = list(
                s.execute(
                    select(ToolPersonRelationship).where(
                        ToolPersonRelationship.person_id == person_id,
                        ToolPersonRelationship.relationship_type.in_(PUBLIC_ROLES),
                        _current_relationship_clause(checked_at=now),
                    )
                ).scalars()
            )
            row = s.get(PersonActivitySummary, person_id)
            if row is None:
                row = PersonActivitySummary(person_id=person_id)
                s.add(row)
            values = _activity_summary_values(relationships, dates, now=now, recent_after=recent_after)
            changed = any(getattr(row, name) != value for name, value in values.items())
            if changed:
                for name, value in values.items():
                    setattr(row, name, value)
            # Restamp only when the summary actually moved, or when the row has
            # aged past the freshness window it declares for itself. Stamping on
            # every pass made this a write-hot table for no new data: the busiest
            # person is attached to most of the catalog, so nearly every refresh
            # queued an UPDATE that set two timestamps and nothing else.
            if changed or row.stale_at is None or row.stale_at <= now:
                row.computed_at = now
                row.stale_at = now + timedelta(days=ACTIVITY_STALE_DAYS)
            summaries.append(row)
    return summaries


def activity_payload(row: PersonActivitySummary | None) -> dict[str, Any]:
    if row is None:
        return {"status": "unknown"}
    return {
        "status": row.activity_status or "unknown",
        "contributionCount": row.contribution_count,
        "recentContributionCount": row.recent_contribution_count,
        "relatedToolCount": row.related_tool_count,
        "verifiedToolCount": row.verified_tool_count,
        "lastContributionAgeDays": (utcnow() - row.last_contribution_at).days if row.last_contribution_at else None,
        "computedAt": row.computed_at.isoformat(timespec="seconds") + "Z" if row.computed_at else "",
    }


def _identifiers_by_person(s: Session, person_ids: set[int]) -> dict[int, list[dict[str, Any]]]:
    result: dict[int, list[dict[str, Any]]] = {}
    rows = s.execute(
        select(PersonIdentifier)
        .where(PersonIdentifier.person_id.in_(person_ids or {-1}), PersonIdentifier.is_current.is_(True))
        .order_by(PersonIdentifier.namespace, PersonIdentifier.value)
    ).scalars()
    for row in rows:
        result.setdefault(row.person_id, []).append(
            {"namespace": row.namespace, "value": row.value, "kind": row.identifier_kind}
        )
    return result


def _public_identity_clause() -> Any:  # noqa: ANN401 - SQLAlchemy boolean expression
    stable_identifier_people = select(PersonIdentifier.person_id).where(
        PersonIdentifier.is_current.is_(True),
        PersonIdentifier.identifier_kind == IDENTIFIER_STABLE,
    )
    identifier_people = select(PersonIdentifier.person_id).where(
        PersonIdentifier.is_current.is_(True),
        or_(
            PersonIdentifier.identifier_kind == IDENTIFIER_STABLE,
            and_(
                PersonIdentifier.identifier_kind == IDENTIFIER_HANDLE,
                PersonIdentifier.source.in_(TRUSTED_PUBLIC_HANDLE_SOURCES),
            ),
        ),
    )
    profile_people = select(PersonProfile.person_id)
    mapped_sources = select(PersonReconciliationMapping.source_person_id).where(
        PersonReconciliationMapping.source_person_id.is_not(None),
        PersonReconciliationMapping.source_person_id.not_in(stable_identifier_people),
        PersonReconciliationMapping.decision.in_(people_policy.APPLIED_IDENTITY_MAPPING_DECISIONS),
    )
    return and_(
        or_(Person.id.in_(identifier_people), Person.id.in_(profile_people)),
        Person.id.not_in(mapped_sources),
    )


def public_profiles_for_wiki_usernames(s: Session, usernames: set[str]) -> dict[str, tuple[str, str]]:
    """Resolve source-declared Wikimedia usernames to current public profiles in one query."""
    if not usernames:
        return {}
    statement = (
        select(PersonIdentifier.normalized_value, Person)
        .join(Person, Person.id == PersonIdentifier.person_id)
        .where(
            PersonIdentifier.namespace == NS_WIKI_USERNAME,
            PersonIdentifier.is_current.is_(True),
            PersonIdentifier.normalized_value.in_(usernames),
            _public_identity_clause(),
        )
    )
    return {
        handle: (person.public_id, "/people/" + canonical_person_slug(person))
        for handle, person in s.execute(statement)
    }


def public_identity_ids(s: Session, person_ids: set[int] | None = None) -> set[int]:
    """Return identities safe to publish as people, based on current evidence."""
    statement = select(Person.id).where(_public_identity_clause())
    if person_ids is not None:
        statement = statement.where(Person.id.in_(person_ids or {-1}))
    return {row[0] for row in s.execute(statement).all()}


def refresh_identity_qualities(s: Session) -> int:
    """Repair denormalized quality labels from current identifier evidence."""
    kinds_by_person: dict[int, set[str]] = {}
    rows = s.execute(
        select(PersonIdentifier.person_id, PersonIdentifier.identifier_kind).where(
            PersonIdentifier.is_current.is_(True)
        )
    ).all()
    for person_id, kind in rows:
        kinds_by_person.setdefault(person_id, set()).add(kind)
    touched = 0
    for person in s.execute(select(Person).order_by(Person.id)).scalars():
        kinds = kinds_by_person.get(person.id, set())
        quality = (
            "stable" if IDENTIFIER_STABLE in kinds else ("handle" if IDENTIFIER_HANDLE in kinds else "display_name")
        )
        if person.identity_quality != quality:
            person.identity_quality = quality
            person.updated_at = utcnow()
            touched += 1
    return touched


def unresolved_attributions(
    s: Session,
    query: str = "",
    *,
    limit: int = 50,
    tool_name: str = "",
) -> list[dict[str, Any]]:
    """Aggregate display-only relationship evidence without inventing people."""
    return search_unresolved_attributions(
        s,
        UnresolvedAttributionQuery(
            query=query,
            page=1,
            page_size=limit,
            tool_name=tool_name,
        ),
    )["results"]


def _unresolved_relationship_breakdown(
    s: Session,
    normalized_labels: set[str],
    *,
    tool_name: str,
    project: str,
    role: str,
) -> dict[str, list[dict[str, Any]]]:
    """Summarize relationship evidence without promoting labels to identities."""
    if not normalized_labels:
        return {}
    checked_at = utcnow()
    statement = (
        select(
            UnresolvedAttributionEvidence.normalized_label,
            UnresolvedAttributionEvidence.relationship_type,
            UnresolvedAttributionEvidence.verification_status,
            func.count(func.distinct(UnresolvedAttributionEvidence.tool_name)),
            func.count(UnresolvedAttributionEvidence.id),
            func.max(UnresolvedAttributionEvidence.confidence),
        )
        .where(
            _current_unresolved_clause(checked_at=checked_at),
            UnresolvedAttributionEvidence.normalized_label.in_(normalized_labels),
            UnresolvedAttributionEvidence.relationship_type.in_(PUBLIC_ROLES),
        )
        .group_by(
            UnresolvedAttributionEvidence.normalized_label,
            UnresolvedAttributionEvidence.relationship_type,
            UnresolvedAttributionEvidence.verification_status,
        )
    )
    if tool_name:
        statement = statement.where(UnresolvedAttributionEvidence.tool_name == tool_name)
    if project:
        statement = statement.join(
            CatalogFacetValue,
            CatalogFacetValue.tool_name == UnresolvedAttributionEvidence.tool_name,
        ).where(
            CatalogFacetValue.field == "wiki",
            func.lower(CatalogFacetValue.value) == project.casefold(),
        )
    if role:
        statement = statement.where(UnresolvedAttributionEvidence.relationship_type == role)

    result: dict[str, list[dict[str, Any]]] = {}
    for label, relationship_type, status, tool_count, evidence_count, confidence in s.execute(statement).all():
        result.setdefault(label, []).append(
            {
                "type": relationship_type,
                "status": status,
                "toolCount": int(tool_count or 0),
                "evidenceCount": int(evidence_count or 0),
                "bestConfidence": int(confidence or 0),
            }
        )
    status_order = {AUTHOR_CLAIM_VERIFIED: 0, AUTHOR_CLAIM_STALE: 1, AUTHOR_CLAIM_UNVERIFIED: 2}
    role_order = {value: index for index, value in enumerate(PUBLIC_ROLES)}
    for rows in result.values():
        rows.sort(
            key=lambda item: (
                role_order.get(item["type"], len(role_order)),
                status_order.get(item["status"], len(status_order)),
            )
        )
    return result


def search_unresolved_attributions(
    s: Session,
    search: UnresolvedAttributionQuery,
) -> dict[str, Any]:
    """Search unresolved labels with totals independent from public people."""
    clean_query = _clean(search.query)
    clean_tool = _clean(search.tool_name)
    checked_at = utcnow()
    statement = (
        select(
            UnresolvedAttributionEvidence.normalized_label,
            func.min(UnresolvedAttributionEvidence.observed_label).label("label"),
            func.count(UnresolvedAttributionEvidence.id).label("attribution_count"),
            func.count(func.distinct(UnresolvedAttributionEvidence.tool_name)).label("tool_count"),
            func.count(UnresolvedAttributionEvidence.id).label("evidence_count"),
            func.max(UnresolvedAttributionEvidence.confidence).label("best_confidence"),
        )
        .where(
            _current_unresolved_clause(checked_at=checked_at),
            UnresolvedAttributionEvidence.relationship_type.in_(PUBLIC_ROLES),
        )
        .group_by(UnresolvedAttributionEvidence.normalized_label)
        .order_by(UnresolvedAttributionEvidence.normalized_label)
    )
    if search.project:
        statement = statement.join(
            CatalogFacetValue,
            CatalogFacetValue.tool_name == UnresolvedAttributionEvidence.tool_name,
        ).where(
            CatalogFacetValue.field == "wiki",
            func.lower(CatalogFacetValue.value) == search.project.casefold(),
        )
    if search.role:
        statement = statement.where(UnresolvedAttributionEvidence.relationship_type == search.role)
    if clean_query:
        statement = statement.where(UnresolvedAttributionEvidence.normalized_label.like(f"%{clean_query.casefold()}%"))
    if clean_tool:
        statement = statement.where(UnresolvedAttributionEvidence.tool_name == clean_tool)
    total = int(s.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0)
    safe_page = max(1, search.page)
    safe_page_size = max(1, min(search.page_size, paging.MAX_PAGE_SIZE))
    rows = list(s.execute(statement.offset((safe_page - 1) * safe_page_size).limit(safe_page_size)).all())
    relationship_breakdown = _unresolved_relationship_breakdown(
        s,
        {row.normalized_label for row in rows},
        tool_name=clean_tool,
        project=search.project,
        role=search.role,
    )
    results = [
        {
            "label": row.label,
            "identityStatus": "unresolved_attribution",
            "attributionCount": row.attribution_count,
            "toolCount": row.tool_count,
            "evidenceCount": row.evidence_count or 0,
            "bestConfidence": row.best_confidence or 0,
            "relationshipTypes": list(
                dict.fromkeys(item["type"] for item in relationship_breakdown.get(row.normalized_label, []))
            ),
            "relationshipBreakdown": relationship_breakdown.get(row.normalized_label, []),
        }
        for row in rows
    ]
    page_count = max(1, (total + safe_page_size - 1) // safe_page_size)
    return {
        "count": total,
        "page": safe_page,
        "pageSize": safe_page_size,
        "pageCount": page_count,
        "nextPage": safe_page + 1 if safe_page < page_count else None,
        "previousPage": safe_page - 1 if safe_page > 1 else None,
        "results": results,
    }


def _person_base_payload(
    person: Person,
    identifiers: list[dict[str, Any]],
    profile: PersonProfile | None,
    activity: PersonActivitySummary | None,
) -> dict[str, Any]:
    identity_quality = (
        "stable"
        if any(identifier.get("kind") == IDENTIFIER_STABLE for identifier in identifiers)
        else (
            IDENTIFIER_HANDLE
            if any(identifier.get("kind") == IDENTIFIER_HANDLE for identifier in identifiers)
            else "profile"
        )
    )
    slug = canonical_person_slug(person)
    return {
        "id": person.public_id,
        "slug": slug,
        "canonicalPath": f"/people/{slug}",
        "displayName": person.display_name,
        "identityQuality": identity_quality,
        "identifiers": identifiers,
        "profile": {
            "bio": profile.bio,
            "avatarUrl": profile.avatar_url,
            "websiteUrl": profile.website_url,
            "location": profile.location,
            "links": profile.links if isinstance(profile.links, list) else [],
        }
        if profile is not None and profile.visibility == "public"
        else {},
        "activity": activity_payload(activity),
    }


def resolve_legacy_handle(s: Session, query: str, *, attribution_context: bool = False) -> dict[str, Any]:
    """Resolve one exact structured handle or return explicit ambiguity.

    Attribution context does not create a second profile namespace. One unique
    current structured handle resolves to the canonical person; matching raw
    evidence is projected there as an unverified current relationship.
    """
    del attribution_context  # compatibility-only query flag; identity policy is now route-independent
    clean_query = _clean(query)
    normalized = _normalized(clean_query)
    if not normalized:
        return {"status": "not_found", "query": clean_query, "matchType": "none", "candidates": []}
    handle_rows = list(
        s.execute(
            select(PersonIdentifier).where(
                PersonIdentifier.namespace.in_(PUBLIC_HANDLE_NAMESPACES),
                PersonIdentifier.normalized_value == normalized,
                PersonIdentifier.is_current.is_(True),
            )
        ).scalars()
    )
    handle_person_ids = public_identity_ids(s, {row.person_id for row in handle_rows})
    matched_namespaces: dict[int, set[str]] = {}
    for row in handle_rows:
        if row.person_id in handle_person_ids:
            matched_namespaces.setdefault(row.person_id, set()).add(row.namespace)

    match_type = "handle"
    candidate_ids = set(handle_person_ids)
    if not candidate_ids:
        display_ids = {
            row[0] for row in s.execute(select(Person.id).where(func.lower(Person.display_name) == normalized)).all()
        }
        candidate_ids = public_identity_ids(s, display_ids)
        match_type = "display_name" if candidate_ids else "none"

    people = list(
        s.execute(
            select(Person).where(Person.id.in_(candidate_ids or {-1})).order_by(Person.display_name, Person.public_id)
        ).scalars()
    )
    identifiers = _identifiers_by_person(s, candidate_ids)
    profiles = {
        row.person_id: row
        for row in s.execute(
            select(PersonProfile).where(
                PersonProfile.person_id.in_(candidate_ids or {-1}),
                PersonProfile.visibility == "public",
            )
        ).scalars()
    }
    activities = {
        row.person_id: row
        for row in s.execute(
            select(PersonActivitySummary).where(PersonActivitySummary.person_id.in_(candidate_ids or {-1}))
        ).scalars()
    }
    candidates = [
        _person_base_payload(person, identifiers.get(person.id, []), profiles.get(person.id), activities.get(person.id))
        | {"matchedNamespaces": sorted(matched_namespaces.get(person.id, set()))}
        for person in people
    ]
    unresolved = [
        attribution
        for attribution in unresolved_attributions(s, clean_query, limit=100)
        if _normalized(attribution.get("label")) == normalized
    ]
    if match_type == "handle" and len(candidates) == 1:
        return {
            "status": "resolved",
            "query": clean_query,
            "matchType": match_type,
            "person": candidates[0],
            "candidates": candidates,
            "unresolvedAttributions": unresolved,
        }
    if candidates or unresolved:
        return {
            "status": "ambiguous",
            "query": clean_query,
            "matchType": match_type,
            "candidates": candidates,
            "unresolvedAttributions": unresolved,
        }
    return {
        "status": "not_found",
        "query": clean_query,
        "matchType": "none",
        "candidates": [],
        "unresolvedAttributions": [],
    }


def _fold_resolved_handle_attributions(
    people: list[dict[str, Any]],
    attributions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Hide unresolved roles already tied to one exact current handle.

    The unresolved evidence remains stored for audit. This projection-only fold
    is deliberately narrower than display-name matching: it requires one unique
    public person with a current structured handle and the same relationship
    role on this exact tool.
    """
    people_by_handle_role: dict[tuple[str, str], set[str]] = {}
    public_roles = set(PUBLIC_ROLES)
    for person in people:
        public_id = str(person.get("id") or "")
        handles = {
            _normalized(identifier.get("value"))
            for identifier in person.get("identifiers", [])
            if isinstance(identifier, dict) and identifier.get("kind") == IDENTIFIER_HANDLE
        }
        roles = {
            str(relationship.get("type") or "")
            for relationship in person.get("relationships", [])
            if isinstance(relationship, dict)
        }
        for handle in handles - {""}:
            for role in roles & public_roles:
                people_by_handle_role.setdefault((handle, role), set()).add(public_id)

    visible: list[dict[str, Any]] = []
    folded = 0
    for attribution in attributions:
        label = _normalized(attribution.get("label"))
        breakdown = [item for item in attribution.get("relationshipBreakdown", []) if isinstance(item, dict)]
        remaining = []
        for item in breakdown:
            role = str(item.get("type") or "")
            if len(people_by_handle_role.get((label, role), set())) == 1:
                folded += int(item.get("evidenceCount") or 0)
            else:
                remaining.append(item)
        if not remaining:
            continue
        projected = dict(attribution)
        projected["relationshipBreakdown"] = remaining
        projected["relationshipTypes"] = list(dict.fromkeys(item["type"] for item in remaining))
        projected["evidenceCount"] = sum(int(item.get("evidenceCount") or 0) for item in remaining)
        projected["attributionCount"] = projected["evidenceCount"]
        projected["bestConfidence"] = max((int(item.get("bestConfidence") or 0) for item in remaining), default=0)
        visible.append(projected)
    return visible, folded


def public_people_summary(s: Session, tool_name: str) -> dict[str, Any]:
    """Return the canonical local people view for a Toolhub tool."""
    clean_tool = _clean(tool_name)
    checked_at = utcnow()
    relationships = list(
        s.execute(
            select(ToolPersonRelationship)
            .where(
                ToolPersonRelationship.tool_name == clean_tool,
                ToolPersonRelationship.relationship_type.in_(PUBLIC_ROLES),
                _current_relationship_clause(checked_at=checked_at),
            )
            .order_by(ToolPersonRelationship.confidence.desc(), ToolPersonRelationship.id)
        ).scalars()
    )
    candidate_attributions = _current_candidate_attributions(
        s,
        tool_name=clean_tool,
        checked_at=checked_at,
    )
    all_person_ids = {row.person_id for row in relationships} | {person_id for _, person_id in candidate_attributions}
    person_ids = public_identity_ids(s, all_person_ids)
    people = {row.id: row for row in s.execute(select(Person).where(Person.id.in_(person_ids or {-1}))).scalars()}
    identifiers = _identifiers_by_person(s, person_ids)
    profiles = {
        row.person_id: row
        for row in s.execute(select(PersonProfile).where(PersonProfile.person_id.in_(person_ids or {-1}))).scalars()
    }
    activities = {
        row.person_id: row
        for row in s.execute(
            select(PersonActivitySummary).where(PersonActivitySummary.person_id.in_(person_ids or {-1}))
        ).scalars()
    }
    evidence = list(
        s.execute(
            select(ToolRelationshipEvidence)
            .where(
                ToolRelationshipEvidence.tool_name == clean_tool,
                ToolRelationshipEvidence.relationship_type.in_(PUBLIC_ROLES),
                ToolRelationshipEvidence.withdrawn_at.is_(None),
                ToolRelationshipEvidence.verification_status.in_((AUTHOR_CLAIM_VERIFIED, AUTHOR_CLAIM_UNVERIFIED)),
                or_(
                    ToolRelationshipEvidence.expires_at.is_(None),
                    ToolRelationshipEvidence.expires_at > checked_at,
                ),
            )
            .order_by(ToolRelationshipEvidence.checked_at.desc(), ToolRelationshipEvidence.id)
        ).scalars()
    )
    evidence_by_key: dict[tuple[int, str], list[ToolRelationshipEvidence]] = {}
    for item in evidence:
        evidence_by_key.setdefault((item.person_id, item.relationship_type), []).append(item)
    items_by_id: dict[int, dict[str, Any]] = {}
    for relationship in relationships:
        person = people.get(relationship.person_id)
        # The candidate query is anchored to a current PersonIdentifier, so the
        # person cannot disappear inside this transaction under normal DB rules.
        if person is None:  # pragma: no cover - defensive against external corruption
            continue
        payload = items_by_id.setdefault(
            person.id,
            _person_base_payload(
                person, identifiers.get(person.id, []), profiles.get(person.id), activities.get(person.id)
            )
            | {"relationships": []},
        )
        supporting = evidence_by_key.get((person.id, relationship.relationship_type), [])
        payload["relationships"].append(public_relationship_payload(person, relationship, supporting))
    relationship_keys = {(row.person_id, row.relationship_type) for row in relationships}
    candidate_by_key: dict[tuple[int, str], list[UnresolvedAttributionEvidence]] = {}
    for attribution, person_id in candidate_attributions:
        key = (person_id, attribution.relationship_type)
        if key not in relationship_keys:
            candidate_by_key.setdefault(key, []).append(attribution)
    for (person_id, relationship_type), supporting in candidate_by_key.items():
        person = people.get(person_id)
        # Candidate rows are resolved through current identifiers belonging to
        # these people in the same transaction.
        if person is None:  # pragma: no cover - defensive against external corruption
            continue
        payload = items_by_id.setdefault(
            person.id,
            _person_base_payload(
                person, identifiers.get(person.id, []), profiles.get(person.id), activities.get(person.id)
            )
            | {"relationships": []},
        )
        payload["relationships"].append(_candidate_relationship_payload(person, relationship_type, supporting))
    items = sorted(
        items_by_id.values(),
        key=lambda item: (-max((role["confidence"] for role in item["relationships"]), default=0), item["id"]),
    )
    counts = {
        role: sum(any(relationship["type"] == role for relationship in item["relationships"]) for item in items)
        for role in PUBLIC_ROLES
    }
    unresolved, folded_unresolved = _fold_resolved_handle_attributions(
        items,
        unresolved_attributions(s, tool_name=clean_tool, limit=100),
    )
    unresolved_counts = {role: sum(role in item["relationshipTypes"] for item in unresolved) for role in PUBLIC_ROLES}
    return {
        "toolName": clean_tool,
        "people": items,
        "counts": counts,
        "unresolvedAttributions": unresolved,
        "unresolvedCounts": unresolved_counts,
        "foldedUnresolvedAttributionCount": folded_unresolved,
        "resolvedRelationshipCount": sum(len(item["relationships"]) for item in items),
        "relationshipCount": len(relationships) + len(candidate_by_key),
        "source": SOURCE_LOCAL,
        "syncStatus": "evolved_real",
        "canonicalAuthority": {"catalog": "toolhub", "profiles": "toolhub-evolved"},
    }


PROFILE_TOOL_FIELDS = (
    "name",
    "title",
    "description",
    "url",
    "icon",
    "keywords",
    "tool_type",
    "for_wikis",
    "deprecated",
    "experimental",
    "modified_date",
    "license",
    "repository",
    "user_docs_url",
    "developer_docs_url",
    "feedback_url",
    "bugtracker_url",
    "translate_url",
    "technology_used",
    "audiences",
    "tasks",
    "available_ui_languages",
    "author",
    "created_by",
)


def _compact_profile_tool(
    name: str,
    canonical: CanonicalToolCache | None,
    projection: CatalogToolProjection | None,
    asset: ToolAssetCache | None,
) -> tuple[dict[str, Any], str]:
    canonical_record = canonical.record if canonical is not None and isinstance(canonical.record, dict) else {}
    projected_record = (
        projection.effective_record if projection is not None and isinstance(projection.effective_record, dict) else {}
    )
    combined = {**canonical_record, **projected_record}
    if not combined:
        return (
            {
                "name": name,
                "title": name,
                "description": "",
                "origin": "profile_relationship",
                "_missingCanonical": True,
            },
            "missing",
        )
    summary = {field: combined[field] for field in PROFILE_TOOL_FIELDS if field in combined}
    summary["name"] = name
    summary["origin"] = "canonical_cache"
    if asset is not None and asset.status == "ready":
        summary["_cachedIconUrl"] = f"/v1/catalog/tools/{name}/icon/"
    return summary, "available"


def person_detail(
    s: Session,
    person_reference: str,
    tool_page: PersonToolPage | None = None,
) -> dict[str, Any] | None:
    reference = _clean(person_reference, 96)
    person = s.execute(
        select(Person).where(
            or_(
                Person.public_id == reference,
                func.lower(Person.public_slug) == reference.casefold(),
            )
        )
    ).scalar_one_or_none()
    if person is None or person.id not in public_identity_ids(s, {person.id}):
        return None
    requested = tool_page or PersonToolPage()
    requested_page = max(1, requested.page)
    page_size = max(1, min(requested.page_size, 50))
    checked_at = utcnow()
    identifiers = _identifiers_by_person(s, {person.id}).get(person.id, [])
    profile = s.get(PersonProfile, person.id)
    activity = s.get(PersonActivitySummary, person.id)
    relationship_names_statement = (
        select(ToolPersonRelationship.tool_name)
        .where(
            ToolPersonRelationship.person_id == person.id,
            ToolPersonRelationship.relationship_type.in_(PUBLIC_ROLES),
            _current_relationship_clause(checked_at=checked_at),
        )
        .group_by(ToolPersonRelationship.tool_name)
    )
    candidate_attributions = _current_candidate_attributions(
        s,
        person_ids={person.id},
        checked_at=checked_at,
    )
    all_tool_names = sorted(
        set(s.execute(relationship_names_statement).scalars()) | {row.tool_name for row, _ in candidate_attributions}
    )
    tool_count = len(all_tool_names)
    verified_tool_count = int(
        s.scalar(
            select(func.count(func.distinct(ToolPersonRelationship.tool_name))).where(
                ToolPersonRelationship.person_id == person.id,
                ToolPersonRelationship.relationship_type.in_(PUBLIC_ROLES),
                _current_verified_clause(checked_at=checked_at),
            )
        )
        or 0
    )
    page_count = max(1, (tool_count + page_size - 1) // page_size)
    page = min(requested_page, page_count)
    tool_names = all_tool_names[(page - 1) * page_size : page * page_size]
    relationships = list(
        s.execute(
            select(ToolPersonRelationship)
            .where(
                ToolPersonRelationship.person_id == person.id,
                ToolPersonRelationship.tool_name.in_(tool_names or {""}),
                ToolPersonRelationship.relationship_type.in_(PUBLIC_ROLES),
                _current_relationship_clause(checked_at=checked_at),
            )
            .order_by(ToolPersonRelationship.tool_name, ToolPersonRelationship.relationship_type)
        ).scalars()
    )
    evidence = list(
        s.execute(
            select(ToolRelationshipEvidence)
            .where(
                ToolRelationshipEvidence.person_id == person.id,
                ToolRelationshipEvidence.tool_name.in_(tool_names or {""}),
                ToolRelationshipEvidence.relationship_type.in_(PUBLIC_ROLES),
                ToolRelationshipEvidence.withdrawn_at.is_(None),
                ToolRelationshipEvidence.verification_status.in_((AUTHOR_CLAIM_VERIFIED, AUTHOR_CLAIM_UNVERIFIED)),
                or_(
                    ToolRelationshipEvidence.expires_at.is_(None),
                    ToolRelationshipEvidence.expires_at > checked_at,
                ),
            )
            .order_by(ToolRelationshipEvidence.checked_at.desc(), ToolRelationshipEvidence.id)
        ).scalars()
    )
    evidence_by_key: dict[tuple[str, str], list[ToolRelationshipEvidence]] = {}
    for item in evidence:
        evidence_by_key.setdefault((item.tool_name, item.relationship_type), []).append(item)
    roles_by_tool: dict[str, list[dict[str, Any]]] = {}
    for row in relationships:
        roles_by_tool.setdefault(row.tool_name, []).append(
            public_relationship_payload(
                person,
                row,
                evidence_by_key.get((row.tool_name, row.relationship_type), []),
            )
        )
    relationship_keys = {(row.tool_name, row.relationship_type) for row in relationships}
    candidate_by_key: dict[tuple[str, str], list[UnresolvedAttributionEvidence]] = {}
    for attribution, _ in candidate_attributions:
        key = (attribution.tool_name, attribution.relationship_type)
        if attribution.tool_name in tool_names and key not in relationship_keys:
            candidate_by_key.setdefault(key, []).append(attribution)
    for (tool_name, relationship_type), supporting in candidate_by_key.items():
        roles_by_tool.setdefault(tool_name, []).append(
            _candidate_relationship_payload(person, relationship_type, supporting)
        )
    canonical_by_name = {
        row.tool_name: row
        for row in s.execute(
            select(CanonicalToolCache).where(CanonicalToolCache.tool_name.in_(tool_names or {""}))
        ).scalars()
    }
    projections_by_name = {
        row.tool_name: row
        for row in s.execute(
            select(CatalogToolProjection).where(CatalogToolProjection.tool_name.in_(tool_names or {""}))
        ).scalars()
    }
    assets_by_name = {
        row.tool_name: row
        for row in s.execute(select(ToolAssetCache).where(ToolAssetCache.tool_name.in_(tool_names or {""}))).scalars()
    }
    tools = []
    for name in tool_names:
        summary, summary_status = _compact_profile_tool(
            name,
            canonical_by_name.get(name),
            projections_by_name.get(name),
            assets_by_name.get(name),
        )
        tools.append(
            {
                "name": name,
                "summary": summary,
                "summaryStatus": summary_status,
                "relationships": roles_by_tool.get(name, []),
            }
        )
    payload = _person_base_payload(person, identifiers, profile, activity)
    payload["activity"] = dict(payload["activity"])
    payload["activity"]["relatedToolCount"] = tool_count
    payload["activity"]["verifiedToolCount"] = verified_tool_count
    return payload | {
        "tools": {
            "count": tool_count,
            "page": page,
            "pageSize": page_size,
            "pageCount": page_count,
            "nextPage": page + 1 if page < page_count else None,
            "previousPage": page - 1 if page > 1 else None,
            "results": tools,
        },
        "toolCount": tool_count,
        "canonicalAuthority": {"catalog": "toolhub", "profiles": "toolhub-evolved"},
    }


def _current_verified_clause(*, checked_at: datetime) -> Any:  # noqa: ANN401 - SQL expression
    return and_(
        ToolPersonRelationship.verification_status == AUTHOR_CLAIM_VERIFIED,
        or_(
            ToolPersonRelationship.expires_at.is_(None),
            ToolPersonRelationship.expires_at > checked_at,
        ),
    )


def _relationship_directory_filter(
    *,
    role: str,
    verification: str,
    project: str,
    checked_at: datetime,
) -> Any:  # noqa: ANN401 - compatibility SQL expression
    """Compatibility wrapper for the extracted directory filter policy."""
    # Local imports avoid a module cycle with people_directory's shared helpers.
    from backend import (  # noqa: PLC0415
        people_directory as _people_directory,
    )

    return _people_directory._relationship_directory_filter(  # noqa: SLF001
        role=role,
        verification=verification,
        project=project,
        checked_at=checked_at,
    )


def _directory_relationship_summaries(
    s: Session,
    person_ids: set[int],
    *,
    checked_at: datetime | None = None,
) -> dict[int, dict[str, Any]]:
    """Compatibility wrapper for extracted relationship aggregation."""
    # Local imports avoid a module cycle with people_directory's shared helpers.
    from backend import (  # noqa: PLC0415
        people_directory as _people_directory,
    )

    return _people_directory._directory_relationship_summaries(s, person_ids, checked_at=checked_at)  # noqa: SLF001


def find_people(s: Session, query: str, *, limit: int = 50) -> list[dict[str, Any]]:
    """Compatibility wrapper for callers that only need the first page."""
    # Local imports avoid a module cycle with people_directory's shared helpers.
    from backend import (  # noqa: PLC0415
        people_directory as _people_directory,
    )

    return _people_directory.find_people(s, query, limit=limit)


def relationship_summaries_by_public_id(
    s: Session,
    public_ids: set[str],
    *,
    checked_at: datetime | None = None,
) -> dict[str, dict[str, Any]]:
    """Compatibility wrapper for public relationship summaries."""
    # Local imports avoid a module cycle with people_directory's shared helpers.
    from backend import (  # noqa: PLC0415
        people_directory as _people_directory,
    )

    return _people_directory.relationship_summaries_by_public_id(s, public_ids, checked_at=checked_at)


def search_people_directory(
    s: Session,
    search: PeopleDirectoryQuery,
) -> dict[str, Any]:
    """Compatibility wrapper for the public people directory."""
    # Local imports avoid a module cycle with people_directory's shared helpers.
    from backend import (  # noqa: PLC0415
        people_directory as _people_directory,
    )

    return _people_directory.search_people_directory(s, search)
