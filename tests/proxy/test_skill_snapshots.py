# SPDX-License-Identifier: GPL-3.0-or-later
"""Review-bound MCP publication through exact Git bytes and public projection."""

import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

import publish_skill
from backend import db, people_index, skill_safety, skill_snapshots
from backend.models import SkillReviewEvent, SkillSnapshot, SkillSnapshotFile

SOURCE = "https://git.example/group/repo"
ROOT = "skills/lookup"
FRONT = b"---\nname: lookup\ndescription: Check tool references\n---\n# Lookup\n"


@pytest.fixture
def database():
    db.configure("sqlite://")
    db.init_schema()


def bundle(revision="a" * 40, **extras):
    return skill_snapshots.build_bundle(SOURCE, ROOT, revision, {"SKILL.md": FRONT, **extras})


def apply(candidate, digest=None, reviewer="curator", tools=("finder",)):
    with db.session_scope() as session:
        return skill_snapshots.store(session, candidate, approve_digest=digest, reviewer=reviewer, tools=tools)


def test_atomic_review_history_and_revocation(database):
    first = bundle()
    uri, artifact_id, digest = first.snapshot.uri, first.snapshot.artifact_id, first.snapshot.digest
    assert apply(first) == "staged"
    with db.session_scope() as session:
        assert not skill_snapshots.public_artifacts(session)
        assert not skill_snapshots.get_skill(session, uri)
    assert apply(bundle(), digest) == "approved"
    assert apply(bundle(), digest) == "approved"
    with db.session_scope() as session:
        artifacts = skill_snapshots.public_artifacts(session, tool_names=["finder"])
        assert [x["evolved"]["mcp"]["resource_uri"] for x in artifacts] == [uri]
        assert artifacts[0]["tool_names"] == ["finder"]
        assert not skill_snapshots.public_artifacts(session, tool_names=[])
        assert len(list(session.scalars(select(SkillReviewEvent)))) == 1
    updated = bundle("b" * 40, **{"references/list.md": b"new"})
    current_uri, current_digest = updated.snapshot.uri, updated.snapshot.digest
    with pytest.raises(skill_snapshots.BundleError, match="exact reviewed digest"):
        apply(updated, digest)
    assert apply(updated, current_digest) == "approved"
    with db.session_scope() as session:
        assert skill_snapshots.get_skill(session, uri) is None
        assert skill_snapshots.read_file(session, uri) is None
        assert skill_snapshots.public_artifacts(session)[0]["evolved"]["content_sha256"] == current_digest
        for wrong_id, wrong_digest, actor in [
            (artifact_id, digest, "reviewer"),
            ("absent", current_digest, "reviewer"),
            (artifact_id, current_digest, ""),
        ]:
            with pytest.raises(skill_snapshots.BundleError):
                skill_snapshots.withdraw(session, wrong_id, wrong_digest, actor)
        for _ in range(2):
            skill_snapshots.withdraw(session, artifact_id, current_digest, "reviewer")
        assert not skill_snapshots.get_skill(session, current_uri)
        assert not skill_snapshots.public_artifacts(session)
    with pytest.raises(skill_snapshots.BundleError, match="withdrawn"):
        apply(bundle("b" * 40, **{"references/list.md": b"new"}), current_digest)

    clean = bundle("c" * 40, **{"references/list.md": b"reviewed fix"})
    assert apply(clean, clean.snapshot.digest) == "approved"
    with pytest.raises(skill_snapshots.BundleError, match="withdrawn"):
        apply(bundle("d" * 40, **{"references/list.md": b"new"}), current_digest)


def test_refused_candidates_never_replace_approval_or_persist_secret_bytes(database):
    first = bundle()
    digest = first.snapshot.digest
    for reviewer in ["", "x" * 256]:
        with pytest.raises(skill_snapshots.BundleError, match="reviewer"):
            apply(bundle(), digest, reviewer)
    assert apply(first, digest) == "approved"
    ambiguous = bundle(**{"references/list.md": b"different bytes at same revision"})
    with pytest.raises(skill_snapshots.BundleError, match="immutable source revision"):
        apply(ambiguous)
    flagged = bundle("b" * 40, **{".env": b"TOKEN=redacted"})
    assert apply(flagged) == "quarantined"
    with pytest.raises(skill_snapshots.BundleError, match="clear analysis"):
        apply(flagged, flagged.snapshot.digest)
    with db.session_scope() as session:
        assert len(list(session.scalars(select(SkillSnapshot)))) == 1
        assert len(list(session.scalars(select(SkillSnapshotFile)))) == 1


def test_policy_upgrade_requires_new_approval_for_public_reads(database, monkeypatch):
    approved = bundle()
    uri, digest = approved.snapshot.uri, approved.snapshot.digest
    assert apply(approved, digest) == "approved"

    monkeypatch.setattr(skill_safety, "POLICY_VERSION", "next-policy")
    refreshed = bundle()
    assert apply(refreshed) == "staged"
    with db.session_scope() as session:
        assert not skill_snapshots.public_artifacts(session)
        assert skill_snapshots.get_skill(session, uri) is None
        assert skill_snapshots.read_file(session, uri) is None

    assert apply(bundle(), digest) == "approved"
    with db.session_scope() as session:
        assert skill_snapshots.get_skill(session, uri) is not None
        assert skill_snapshots.read_file(session, uri) is not None


@pytest.mark.parametrize(
    "body",
    [
        b"no frontmatter",
        b"",
        b"---\nno terminator",
        b"---\nname: [\n---",
        b"---\nname: &alias lookup\ndescription: *alias\n---",
        b"---\nname: lookup\nname: duplicate\n---",
        b"---\ntrue: key\n---",
        b"---\nname: " + b"[" * 25 + b"]" * 25 + b"\n---",
        b"---\nname: " + b"x" * 65537 + b"\n---",
        b"---\n- array\n---",
        b"---\nname: Name\ndescription: OK\n---",
        b"---\nname: lookup\ndescription: 123\n---",
        b"---\nname: lookup\ndescription: ' '\n---",
        b"---\nname: lookup\ndescription: " + b"x" * 1025 + b"\n---",
        b"---\nname: lookup\ndescription: OK\nlicense: 2\n---",
        b"---\nname: lookup\ndescription: OK\nmetadata: []\n---",
        b"---\nname: lookup\ndescription: OK\nmetadata:\n  version: 1\n---",
        b"---\nname: lookup\ndescription: OK\ncompatibility: " + b"x" * 501 + b"\n---",
    ],
)
def test_invalid_frontmatter(body):
    with pytest.raises(skill_snapshots.BundleError):
        skill_snapshots.build_bundle(SOURCE, ROOT, "a" * 40, {"SKILL.md": body})


def test_invalid_inventory_and_names():
    for files in [
        {},
        {"SKILL.md": FRONT, **{str(i): b"" for i in range(512)}},
        {"SKILL.md": FRONT, "large": b"x" * (16 * 1024 * 1024)},
    ]:
        with pytest.raises(skill_snapshots.BundleError):
            skill_snapshots.build_bundle(SOURCE, ROOT, "a" * 40, files)
    for name in ["a" * 65, "bad--name"]:
        with pytest.raises(skill_snapshots.BundleError):
            skill_snapshots.build_bundle(
                SOURCE, "skills/" + name, "a" * 40, {"SKILL.md": FRONT.replace(b"lookup", name.encode())}
            )


def test_operator_git_source_and_cli(tmp_path, monkeypatch, capsys):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args]).decode().strip()

    git("init", "-q")
    git("remote", "add", "origin", "git@git.example:group/repo.git")
    folder = tmp_path / ROOT
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_bytes(FRONT)
    git("add", ROOT)
    git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-qm", "seed skill")
    revision = git("rev-parse", "HEAD")
    (folder / "SKILL.md").write_text("dirty pending content")
    args = ["--source", SOURCE, "--root", ROOT, "--repo-dir", str(tmp_path), "--revision", revision]
    monkeypatch.delenv("TOOLHUB_DB_URL", raising=False)
    assert publish_skill.main([*args, "--check-only"]) == 0
    candidate = publish_skill.read_git_bundle(tmp_path, ROOT, revision, SOURCE)
    assert candidate.files[0].body == FRONT
    with pytest.raises(SystemExit):
        publish_skill.main(args)
    monkeypatch.setenv("TOOLHUB_DB_URL", "sqlite:///" + str(tmp_path / "local.db"))
    assert publish_skill.main(args) == 0
    assert (
        publish_skill.main(
            [*args, "--approve-digest", candidate.snapshot.digest, "--reviewer", "operator", "--tool", "demo"]
        )
        == 0
    )
    assert publish_skill.main([*args, "--withdraw-digest", candidate.snapshot.digest, "--reviewer", "operator"]) == 0
    assert '"status": "withdrawn"' in capsys.readouterr().out
    for root, ref, origin in [
        (ROOT, revision, "https://wrong.example/group/repo"),
        ("../path", revision, SOURCE),
        (ROOT, "HEAD", SOURCE),
        (ROOT, git("rev-parse", "HEAD^{tree}"), SOURCE),
        (ROOT, revision, "https://token@git.example/group/repo"),
    ]:
        with pytest.raises(skill_snapshots.BundleError):
            publish_skill.read_git_bundle(tmp_path, root, ref, origin)
    (folder / "unsafe").symlink_to(tmp_path / "elsewhere")
    git("add", ROOT)
    git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-qm", "add symbolic link")
    with pytest.raises(skill_snapshots.BundleError, match="non-regular"):
        publish_skill.read_git_bundle(tmp_path, ROOT, git("rev-parse", "HEAD"), SOURCE)


def test_skill_author_projection_preserves_source_spelling_and_links_only_public_wiki_identifiers(database):
    authors = [
        {"name": "Andrew Lih", "wiki_username": "Fuzheado"},
        "Another Author",
        {"name": "Toolforge Only", "wiki_username": "ShellOnly"},
        {"name": "No Public Profile", "wiki_username": "PrivateOnly"},
        {"wiki_username": "WikiOnly"},
        None,
    ]
    candidate = skill_snapshots.build_bundle(
        "https://github.com/fuzheado/wiki-skills", ROOT, "a" * 40, {"SKILL.md": FRONT}
    )
    candidate.snapshot.manifest[0]["_meta"] = {skill_snapshots.NAMESPACE + "attribution": {"author": authors}}
    assert apply(candidate, candidate.snapshot.digest) == "approved"
    with db.session_scope() as session:
        person = people_index.ensure_person(session, wiki_username="Fuzheado", wikimedia_global_user_id="123")
        people_index.ensure_person(session, toolforge_username="ShellOnly", toolforge_uid_number="324")
        people_index.ensure_person(session, wiki_username="PrivateOnly")
        projected = skill_snapshots.public_artifacts(session)[0]["evolved"]["authors"]
        assert projected[0] == {
            "display": "Andrew Lih",
            "name": "Andrew Lih",
            "wiki_username": "Fuzheado",
            "github_login": "fuzheado",
            "person_id": person.public_id,
            "profile_url": "/people/" + people_index.canonical_person_slug(person),
        }
        assert [author["display"] for author in projected[1:]] == [
            "Another Author", "Toolforge Only", "No Public Profile", "WikiOnly"
        ]
        assert all("person_id" not in author and "github_login" not in author for author in projected[1:])
