# SPDX-License-Identifier: GPL-3.0-or-later
"""Contract tests for the production post-deploy smoke probe."""

import base64
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import post_deploy_smoke as smoke  # noqa: E402


def encoded(value):
    return json.dumps(value).encode()


def test_readiness_requires_the_database_backed_health_contract():
    probe = smoke.PROBES[0]
    assert smoke.validate_probe(probe, 200, encoded({"ok": True})) == {"name": "readiness", "status": 200}
    with pytest.raises(ValueError, match="not healthy"):
        smoke.validate_probe(probe, 503, encoded({"ok": False}))


def test_catalog_requires_a_nonempty_local_generation():
    probe = smoke.PROBES[1]
    healthy = {
        "source": "local_replica",
        "status": "idle",
        "recordCount": 42,
        "generation": 7,
        "stale": False,
        "upstreamOnRequest": False,
    }
    assert smoke.validate_probe(probe, 200, encoded(healthy))["status"] == 200
    with pytest.raises(ValueError, match="completed generation"):
        smoke.validate_probe(probe, 200, encoded({**healthy, "recordCount": 0, "status": "unavailable"}))
    with pytest.raises(ValueError, match="request-safe local replica"):
        smoke.validate_probe(probe, 200, encoded({**healthy, "upstreamOnRequest": True}))


def test_capabilities_require_auth_and_write_availability_to_agree():
    probe = smoke.PROBES[2]
    payload = {"oauth": True, "officialWrites": True, "devLogin": False, "issueReports": True}
    assert smoke.validate_probe(probe, 200, encoded(payload))["name"] == "capabilities"
    with pytest.raises(ValueError, match="disagrees"):
        smoke.validate_probe(probe, 200, encoded({**payload, "officialWrites": False}))


def test_write_probe_accepts_only_an_auth_or_csrf_refusal():
    probe = smoke.PROBES[3]
    assert smoke.validate_probe(probe, 403, encoded({"error": "forbidden"}))["name"] == "write-guard"
    with pytest.raises(ValueError, match="was not rejected"):
        smoke.validate_probe(probe, 200, encoded({"ok": True}))


def test_every_probe_requires_a_json_object():
    with pytest.raises(ValueError, match="did not return JSON"):
        smoke.validate_probe(smoke.PROBES[0], 200, b"<html>")
    with pytest.raises(ValueError, match="expected an object"):
        smoke.validate_probe(smoke.PROBES[0], 200, b"[]")


def test_run_fetches_and_validates_every_probe(monkeypatch):
    payloads = {
        "readiness": (200, encoded({"ok": True})),
        "catalog": (
            200,
            encoded(
                {
                    "source": "local_replica",
                    "status": "idle",
                    "recordCount": 1,
                    "generation": 1,
                    "stale": False,
                    "upstreamOnRequest": False,
                }
            ),
        ),
        "capabilities": (
            200,
            encoded({"oauth": False, "officialWrites": False, "devLogin": False, "issueReports": False}),
        ),
        "write-guard": (401, encoded({"error": "authentication required"})),
    }
    monkeypatch.setattr(smoke, "fetch", lambda probe, _base, _timeout: payloads[probe.name])
    monkeypatch.setattr(smoke, "verify_published_skill", lambda _base, _timeout: {"name": "mcp-skill-provider"})

    assert [row["name"] for row in smoke.run("https://example.test", 1)] == [*(probe.name for probe in smoke.PROBES), "mcp-skill-provider"]


@pytest.mark.parametrize("tamper", [False, True])
def test_skill_smoke_discovers_and_reads_the_deployed_bundle(tmp_path, monkeypatch, tamper):
    monkeypatch.setattr(smoke, "SKILL_ROOT", tmp_path)
    files = {"SKILL.md": b"# Catalog discovery\n", "references/catalog.md": b"Use site search.\n"}
    (tmp_path / "references").mkdir()
    for relative, content in files.items():
        (tmp_path / relative).write_bytes(content)
    entries = [
        {"path": relative, "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest()}
        for relative, data in files.items()
    ]
    digest = hashlib.sha256(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    root_uri = f"skill://toolhub-evolved/source/{digest}/{smoke.SKILL_NAME}/"
    uri = root_uri + "SKILL.md"
    results = {
        "server/discover": {
            "supportedVersions": [smoke.MCP_VERSION],
            "capabilities": {"extensions": {smoke.SKILL_EXTENSION: {}}},
        },
        "skills/get": {
            "resultType": "complete",
            "ttlMs": 300,
            "cacheScope": "public",
            "skill": {
                "uri": uri,
                "frontmatter": {"name": smoke.SKILL_NAME},
                "resources": [
                    {"uri": root_uri + e["path"], "size": e["size"], "digest": e["digest"]}
                    for e in entries
                ],
            },
        },
    }
    requests = []

    def fetch(probe, _base, _timeout):
        requests.append(probe.name)
        if probe.name == "skill catalog":
            assert probe.path == f"/v1/catalog/artifacts/?artifact_type=skill&q={smoke.SKILL_NAME}"
            return 200, encoded({
                "results": [{
                    "name": smoke.SKILL_NAME,
                    "evolved": {
                        "artifact_type": "skill",
                        "artifact_id": smoke.SKILL_ARTIFACT_ID,
                        "content_sha256": digest,
                        "mcp": {"resource_uri": uri},
                    },
                }],
            })
        body = json.loads(probe.body)
        assert probe.path == "/mcp"
        assert probe.headers["Mcp-Method"] == body["method"] == probe.name
        assert probe.headers["MCP-Protocol-Version"] == smoke.MCP_VERSION
        assert body["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] == smoke.MCP_VERSION
        if probe.name == "resources/read":
            file_uri = body["params"]["uri"]
            assert probe.headers["Mcp-Name"] == file_uri
            relative = file_uri.removeprefix(root_uri)
            data = files[relative]
            content = {"uri": file_uri, "text": data.decode()}
            if relative != "SKILL.md":
                content = {"uri": file_uri, "blob": base64.b64encode(b"tampered" if tamper else data).decode()}
            result = {"contents": [content]}
        else:
            result = results[probe.name]
        return 200, encoded({"jsonrpc": "2.0", "id": body["id"], "result": result})

    monkeypatch.setattr(smoke, "fetch", fetch)
    if tamper:
        with pytest.raises(ValueError, match="content differs"):
            smoke.verify_published_skill("https://example.test", 1)
    else:
        assert smoke.verify_published_skill("https://example.test", 1) == {
            "name": "mcp-skill-provider", "status": 200, "uri": uri, "files": 2,
        }
    assert requests == ["skill catalog", "server/discover", "skills/get", "resources/read", "resources/read"]


def test_skill_smoke_rejects_missing_catalog_reference(monkeypatch):
    monkeypatch.setattr(smoke, "fetch", lambda *_args: (200, encoded({"results": []})))
    with pytest.raises(ValueError, match="no published"):
        smoke.verify_published_skill("https://example.test", 1)
