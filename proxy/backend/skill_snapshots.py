# SPDX-License-Identifier: GPL-3.0-or-later
"""Publish exact reviewed bundles and serve only the current public version."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import yaml
from sqlalchemy import delete, select

from backend import people_index, skill_safety
from backend.models import (
    SkillPublication,
    SkillRelatedTool,
    SkillReviewEvent,
    SkillSnapshot,
    SkillSnapshotFile,
    utcnow,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from sqlalchemy.orm import Session
    from sqlalchemy.sql import Select

NAMESPACE = "org.toolforge.toolhub-evolved/"
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_NAME = 64
MAX_COMPATIBILITY = 500
MAX_REVIEWER = 255
MAX_DESCRIPTION = 1024
MAX_HEADER_BYTES = 64 * 1024
MAX_YAML_DEPTH = 24


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class BundleError(ValueError):
    """The supplied source, inventory, or review is ineligible for publication."""


def _fail(reason: str) -> None:
    raise BundleError(reason)


def _yaml_values(loader: yaml.SafeLoader, node: yaml.MappingNode) -> dict:
    pairs = loader.construct_pairs(node, deep=True)
    if any(not isinstance(key, str) for key, _value in pairs) or len(dict(pairs)) != len(pairs):
        _fail("YAML keys must be unique strings")
    return dict(pairs)


class _FrontmatterLoader(yaml.SafeLoader):
    """A safe YAML mapping with unambiguous JSON-compatible keys."""


_FrontmatterLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _yaml_values)


def _parse_frontmatter(body: bytes) -> dict:
    try:
        # Split only the header, so an ordinary Markdown rule in the body is harmless.
        lines = body.decode("utf-8").splitlines()
        if not lines or lines[0] != "---":
            _fail("SKILL.md must start with YAML frontmatter")
        end = lines.index("---", 1)
        header = "\n".join(lines[1:end])
        if len(header.encode()) > MAX_HEADER_BYTES:
            _fail("frontmatter exceeds size limit")
        depth = 0
        for event in yaml.parse(header, Loader=yaml.SafeLoader):
            if getattr(event, "anchor", None):
                _fail("YAML anchors and aliases are not supported")
            if isinstance(event, yaml.events.CollectionStartEvent):
                depth += 1
            if isinstance(event, yaml.events.CollectionEndEvent):
                depth -= 1
            if depth > MAX_YAML_DEPTH:
                _fail("frontmatter exceeds depth limit")
        metadata = yaml.load(header, Loader=_FrontmatterLoader)  # noqa: S506 - subclasses SafeLoader
        json.dumps(metadata, allow_nan=False)
    except (ValueError, TypeError, yaml.YAMLError) as exc:
        msg = "SKILL.md has invalid YAML frontmatter"
        raise BundleError(msg) from exc
    return metadata


def _frontmatter(body: bytes, name: str) -> dict:
    metadata = _parse_frontmatter(body)
    if (
        not isinstance(metadata, dict)
        or metadata.get("name") != name
        or len(name) > MAX_NAME
        or not _NAME.fullmatch(name)
    ):
        _fail("skill directory and valid frontmatter name must agree")
    description = metadata.get("description")
    if not isinstance(description, str) or not description.strip() or len(description) > MAX_DESCRIPTION:
        _fail("skill description must be a non-empty string of at most 1024 characters")
    for key in ("license", "compatibility", "allowed-tools"):
        if key in metadata and not isinstance(metadata[key], str):
            _fail("optional Agent Skills fields must be strings")
    if len(metadata.get("compatibility", "")) > MAX_COMPATIBILITY:
        _fail("compatibility exceeds the Agent Skills length limit")
    custom = metadata.get("metadata", {})
    if not isinstance(custom, dict) or not all(isinstance(value, str) for value in custom.values()):
        _fail("frontmatter metadata must map strings to strings")
    return metadata


@dataclass(frozen=True)
class Bundle:
    """Verified revision metadata and cached bytes waiting for review."""

    snapshot: SkillSnapshot
    files: tuple[SkillSnapshotFile, ...]


def build_bundle(repository: str, root: str, revision: str, files: Mapping[str, bytes]) -> Bundle:
    """Construct an immutable bundle from one exact source inventory."""
    name = PurePosixPath(root).name
    if "SKILL.md" not in files:
        _fail("skill has no SKILL.md")
    if len(files) > skill_safety.MAX_REVIEW_FILES or sum(map(len, files.values())) > skill_safety.MAX_REVIEW_BYTES:
        _fail("skill inventory exceeds the extension limits")
    frontmatter = _frontmatter(files["SKILL.md"], name)
    artifact_key = _hash(f"{repository}\n{root}")
    artifact_id = f"skill:{artifact_key}"
    snapshot_id = _hash(f"{artifact_id}\n{revision}")
    digest = skill_safety.bundle_digest(files)
    prefix = f"skill://toolhub-evolved/{artifact_key}/{digest}/{name}/"
    resources = []
    manifest = []
    for path, body in sorted(files.items()):
        uri = prefix + quote(path, safe="/")
        file_digest = "sha256:" + hashlib.sha256(body).hexdigest()
        mime = (
            "text/markdown"
            if path.lower().endswith(".md")
            else mimetypes.guess_type(path)[0] or "application/octet-stream"
        )
        resources.append(
            SkillSnapshotFile(
                snapshot_id=snapshot_id,
                uri_hash=_hash(uri),
                uri=uri,
                name=path,
                mime=mime,
                size=len(body),
                digest=file_digest,
                body=body,
            )
        )
        manifest.append({"uri": uri, "size": len(body), "digest": file_digest})
    snapshot = SkillSnapshot(
        id=snapshot_id,
        artifact_id=artifact_id,
        repository=repository,
        root=root,
        revision=revision,
        digest=digest,
        uri=prefix + "SKILL.md",
        frontmatter=frontmatter,
        manifest=manifest,
        analysis=skill_safety.analyze_bundle(files, content_sha256=digest),
    )
    return Bundle(snapshot, tuple(resources))


def store(
    session: Session, bundle: Bundle, *, approve_digest: str | None, reviewer: str, tools: Collection[str]
) -> str:
    """Stage atomically, retaining the current public pointer until exact approval."""
    candidate = bundle.snapshot
    analysis = candidate.analysis
    if (analysis["status"], analysis["policy"], analysis["content_sha256"]) != (
        "clear",
        skill_safety.POLICY_VERSION,
        candidate.digest,
    ):
        if approve_digest is None:
            return "quarantined"
        _fail("skill lacks a clear analysis for the reviewed bytes and current policy")
    saved = session.get(SkillSnapshot, candidate.id, with_for_update=True)
    if saved is None:
        session.add(candidate)
        session.flush()
        session.add_all(bundle.files)
    elif saved.digest != candidate.digest:
        _fail("immutable source revision already has a different manifest")
    else:
        saved.analysis = candidate.analysis
    if approve_digest is None:
        return "staged"
    if not reviewer.strip() or len(reviewer) > MAX_REVIEWER or approve_digest != candidate.digest:
        _fail("approval requires a named reviewer and the exact reviewed digest")
    publication = session.get(SkillPublication, candidate.artifact_id, with_for_update=True)
    if publication is None:
        publication = SkillPublication(artifact_id=candidate.artifact_id)
        session.add(publication)
    else:
        withdrawn = (
            select(SkillReviewEvent.id)
            .join(SkillSnapshot)
            .where(
                SkillSnapshot.artifact_id == candidate.artifact_id,
                SkillSnapshot.digest == candidate.digest,
                SkillReviewEvent.action == "withdrawn",
            )
            .limit(1)
        )
        if session.scalar(withdrawn) is not None:
            _fail("skill digest is withdrawn")
    previous_links = (
        set(
            session.scalars(
                select(SkillRelatedTool.tool_name).where(SkillRelatedTool.artifact_id == candidate.artifact_id)
            )
        )
        if publication.snapshot_id
        else set()
    )
    if (publication.snapshot_id, publication.policy, publication.reviewer, previous_links) == (
        candidate.id,
        skill_safety.POLICY_VERSION,
        reviewer,
        set(tools),
    ):
        return "approved"
    session.add(SkillReviewEvent(snapshot_id=candidate.id, action="approved", reviewer=reviewer))
    publication.snapshot_id = candidate.id
    publication.policy = skill_safety.POLICY_VERSION
    publication.withdrawn = False
    publication.reviewer = reviewer
    publication.reviewed_at = utcnow()
    session.flush()
    session.execute(delete(SkillRelatedTool).where(SkillRelatedTool.artifact_id == candidate.artifact_id))
    session.add_all(SkillRelatedTool(artifact_id=candidate.artifact_id, tool_name=name) for name in sorted(set(tools)))
    return "approved"


def withdraw(session: Session, artifact_id: str, digest: str, reviewer: str) -> None:
    """Withdraw exactly the reviewed published snapshot from every public lookup."""
    publication = session.get(SkillPublication, artifact_id, with_for_update=True)
    if publication is None or session.get_one(SkillSnapshot, publication.snapshot_id).digest != digest:
        _fail("no current publication matches the withdrawal digest")
    if not reviewer.strip() or len(reviewer) > MAX_REVIEWER:
        _fail("withdrawal requires a named reviewer")
    if publication.withdrawn:
        return
    session.add(SkillReviewEvent(snapshot_id=publication.snapshot_id, action="withdrawn", reviewer=reviewer))
    publication.withdrawn = True
    publication.reviewer = reviewer
    publication.reviewed_at = utcnow()


def _published(query: Select) -> Select:
    return query.join(SkillPublication, SkillPublication.snapshot_id == SkillSnapshot.id).where(
        SkillPublication.withdrawn.is_(False),
        SkillPublication.policy == skill_safety.POLICY_VERSION,
    )


def _entry(snapshot: SkillSnapshot) -> dict:
    return {
        "uri": snapshot.uri,
        "frontmatter": snapshot.frontmatter,
        "resources": snapshot.manifest,
        "_meta": {
            NAMESPACE + "artifactId": snapshot.artifact_id,
            NAMESPACE + "repository": snapshot.repository,
            NAMESPACE + "root": snapshot.root,
            NAMESPACE + "revision": snapshot.revision,
            NAMESPACE + "contentSha256": snapshot.digest,
        },
    }


def list_skills(session: Session, offset: int, limit: int) -> list[dict]:
    """Page complete manifests without reading a single file body."""
    query = _published(select(SkillSnapshot)).order_by(SkillSnapshot.id).offset(offset).limit(limit)
    return [_entry(row) for row in session.scalars(query)]


def get_skill(session: Session, uri: str) -> dict | None:
    """Resolve an exact SKILL.md URI straight to its public manifest."""
    row = session.scalar(_published(select(SkillSnapshot)).where(SkillSnapshot.uri == uri))
    return _entry(row) if row is not None and row.uri == uri else None


def _files(query: Select) -> Select:
    return _published(query.join(SkillSnapshot, SkillSnapshot.id == SkillSnapshotFile.snapshot_id))


def list_files(session: Session, offset: int, limit: int) -> list[dict]:
    """Page resource metadata without materializing contents."""
    file = SkillSnapshotFile
    query = (
        _files(select(file.uri, file.name, file.mime, file.size, SkillSnapshot.frontmatter))
        .order_by(file.snapshot_id, file.uri_hash)
        .offset(offset)
        .limit(limit)
    )
    result = []
    for uri, path, mime, size, frontmatter in session.execute(query):
        item = {"uri": uri, "name": path, "mimeType": mime, "size": size}
        if path == "SKILL.md":
            item.update(name=frontmatter["name"], description=frontmatter["description"])
        result.append(item)
    return result


def read_file(session: Session, uri: str) -> SkillSnapshotFile | None:
    """Read one exact current resource, including its original bytes."""
    row = session.scalar(_files(select(SkillSnapshotFile)).where(SkillSnapshotFile.uri_hash == _hash(uri)))
    return row if row is not None and row.uri == uri else None


def _source_authors(row: SkillSnapshot) -> list[dict[str, str]]:
    entrypoint = next((resource for resource in row.manifest if resource["uri"] == row.uri), {})
    attribution = entrypoint.get("_meta", {}).get(NAMESPACE + "attribution", {})
    raw = (
        attribution.get("author") or row.frontmatter.get("author") or row.frontmatter.get("metadata", {}).get("author")
    )
    owner = re.fullmatch(r"https://github\.com/([a-zA-Z0-9-]+)/[a-zA-Z0-9_.-]+/?", row.repository)
    authors = []
    for value in raw if isinstance(raw, list) else [raw]:
        fields = value if isinstance(value, dict) else {"name": value}
        name = fields.get("name")
        wiki = fields.get("wiki_username")
        name = name.strip() if isinstance(name, str) else ""
        wiki = wiki.strip() if isinstance(wiki, str) else ""
        if name or wiki:
            author = {"display": name or wiki, "name": name, "wiki_username": wiki}
            if owner and owner[1].casefold() == wiki.casefold():
                author["github_login"] = owner[1]
            authors.append(author)
    return authors


def public_artifacts(session: Session, *, tool_names: Collection[str] | None = None) -> list[dict[str, Any]]:
    """Project published manifests and their canonical tool relationships."""
    query = _published(select(SkillSnapshot))
    if tool_names is not None:
        related = select(SkillRelatedTool.artifact_id).where(SkillRelatedTool.tool_name.in_(tool_names))
        query = query.where(SkillSnapshot.artifact_id.in_(related))
    rows = list(session.scalars(query.order_by(SkillSnapshot.artifact_id)))
    if not rows:
        return []
    relations = {row.artifact_id: [] for row in rows}
    relation_query = (
        select(SkillRelatedTool).where(SkillRelatedTool.artifact_id.in_(relations)).order_by(SkillRelatedTool.tool_name)
    )
    for link in session.scalars(relation_query):
        relations[link.artifact_id].append(link.tool_name)
    authors_by_id = {row.artifact_id: _source_authors(row) for row in rows}
    authors = [author for group in authors_by_id.values() for author in group]
    profiles = people_index.public_profiles_for_wiki_usernames(
        session, {author["wiki_username"].casefold() for author in authors if author["wiki_username"]}
    )
    for author in authors:
        if profile := profiles.get(author["wiki_username"].casefold()):
            author["person_id"], author["profile_url"] = profile
    return [
        {
            "name": row.frontmatter["name"],
            "description": row.frontmatter["description"],
            "tool_names": relations[row.artifact_id],
            "evolved": {
                "artifact_type": "skill",
                "authors": authors_by_id[row.artifact_id],
                "artifact_id": row.artifact_id,
                "source": {"id": row.repository, "repository": row.repository},
                "revision": row.revision,
                "content_sha256": row.digest,
                "visibility": "public",
                "review_status": "approved",
                "analysis": row.analysis,
                "skill": {
                    "root": row.root,
                    "entrypoint": "SKILL.md",
                    "frontmatter": row.frontmatter,
                    "resources": row.manifest,
                },
                "mcp": {"resource_uri": row.uri, "ready": True},
            },
        }
        for row in rows
    ]
