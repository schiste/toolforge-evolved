# SPDX-License-Identifier: GPL-3.0-or-later
"""MCP tool discovery links only to published local Skill snapshots."""

import json

import pytest
from flask import Flask

import backend
from backend import db, security, skill_snapshots
from backend.models import CanonicalToolCache, utcnow


@pytest.fixture
def client():
    app = Flask(__name__)
    backend.register(app, db_url="sqlite://", secret_key="test-secret", trusted_hosts=backend.LOCAL_TRUSTED_HOSTS)
    app.testing = True
    security.clear_rate_limits()
    return app.test_client()


def _call_tool(client, name, arguments):
    response = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
    )
    assert response.status_code == 200
    result = response.get_json()["result"]
    assert result["isError"] is False
    assert result["structuredContent"] == json.loads(result["content"][0]["text"])
    return result["structuredContent"]


def _store_skill(session, name, description, *, approved=True, tools=()):
    body = f"---\nname: {name}\ndescription: {description}\n---\nBrowse the Wikimedia tool catalog.\n".encode()
    bundle = skill_snapshots.build_bundle("https://example.test/skills", f"skills/{name}", "a" * 40, {"SKILL.md": body})
    snapshot = bundle.snapshot
    skill_snapshots.store(
        session, bundle, approve_digest=snapshot.digest if approved else None, reviewer="Reviewer", tools=tools
    )
    return {
        "name": name,
        "description": description,
        "evolved": {
            "artifact_type": "skill",
            "artifact_id": snapshot.artifact_id,
            "revision": snapshot.revision,
            "content_sha256": snapshot.digest,
            "mcp": {"resource_uri": snapshot.uri, "ready": True},
        },
    }


def test_search_tools_returns_independent_skill_references(client):
    with db.session_scope() as session:
        reference = _store_skill(session, "toolhub-discovery", "Find tools by catalog metadata.")
        _store_skill(session, "pending-discovery", "Find tools by catalog metadata.", approved=False)

    result = _call_tool(client, "search_tools", {"query": "toolhub-discovery"})
    assert result == {"tools": [], "returned": 0, "artifacts": [reference]}
    assert _call_tool(client, "search_tools", {"query": "catalog metadata"})["artifacts"] == [reference]


def test_search_and_detail_return_compact_approved_relationships(client):
    now = utcnow()
    with db.session_scope() as session:
        session.add(
            CanonicalToolCache(
                tool_name="alpha",
                record={"name": "alpha", "title": "Alpha", "description": "Wiki archaeology", "tool_type": "web app"},
                fetched_at=now,
                expires_at=now,
                stale_until=now,
            )
        )
        reference = _store_skill(session, "lookup", "Find a catalog entry.", tools=["alpha"])
        _store_skill(session, "private-lookup", "Pending catalog helper.", approved=False, tools=["alpha"])

    search = _call_tool(client, "search_tools", {"query": "archaeology", "limit": 1})
    assert search["returned"] == 1
    assert search["artifacts"] == []
    (tool,) = search["tools"]
    assert tool["name"] == "alpha"
    assert tool["tool_type"] == "web app"
    assert tool["related_artifacts"] == [reference]

    detail = _call_tool(client, "get_tool", {"name": "alpha"})
    assert detail["record"]["title"] == "Alpha"
    assert detail["record"]["tool_type"] == "web app"
    assert detail["related_artifacts"] == [reference]
    evolved = reference["evolved"]
    with db.session_scope() as session:
        skill_snapshots.withdraw(session, evolved["artifact_id"], evolved["content_sha256"], "Reviewer")

    assert "related_artifacts" not in _call_tool(client, "get_tool", {"name": "alpha"})
    assert "related_artifacts" not in _call_tool(client, "search_tools", {"query": "archaeology"})["tools"][0]
