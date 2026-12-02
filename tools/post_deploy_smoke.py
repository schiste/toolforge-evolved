# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify the public production contract before a deployment is promoted."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

HTTP_OK = 200
EXPECTED_WRITE_REFUSALS = {401, 403}
MCP_VERSION = "2026-07-28"
SKILL_NAME = "toolhub-discovery"
SKILL_ARTIFACT_ID = "skill:a1c8149549faebb627c014641cd1586f40876e0746f8b93b251d66bf8dc9cf2f"
SKILL_EXTENSION = "io.modelcontextprotocol/skills"
SKILL_ROOT = Path(__file__).resolve().parents[1] / "skills" / SKILL_NAME


@dataclass(frozen=True)
class Probe:
    """One non-mutating production request and its response contract."""

    name: str
    path: str
    method: str = "GET"
    body: bytes | None = None
    headers: dict[str, str] | None = None


PROBES = (
    Probe("readiness", "/healthz"),
    Probe("catalog", "/v1/catalog/health/"),
    Probe("capabilities", "/v1/config/"),
    # An anonymous, CSRF-less write attempt must be rejected before payload
    # validation or upstream I/O. This proves the write route and its guard are
    # both live without changing production data.
    Probe("write-guard", "/v1/write/tools/", method="POST", body=b"{}"),
)


def _json_object(raw: bytes, name: str) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{name} did not return JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{name} returned {type(value).__name__}, expected an object")
    return value


def validate_probe(probe: Probe, status: int, raw: bytes) -> dict[str, Any]:
    """Validate one response and return its bounded diagnostic summary."""
    payload = _json_object(raw, probe.name)
    if probe.name == "readiness":
        if status != HTTP_OK or payload.get("ok") is not True:
            raise ValueError(f"readiness is not healthy (HTTP {status})")
    elif probe.name == "catalog":
        required = {"source", "status", "recordCount", "generation", "stale", "upstreamOnRequest"}
        missing = sorted(required - payload.keys())
        if status != HTTP_OK or missing:
            raise ValueError(f"catalog health contract is incomplete (HTTP {status}, missing={missing})")
        if payload["source"] != "local_replica" or payload["upstreamOnRequest"] is not False:
            raise ValueError("catalog health does not describe the request-safe local replica")
        if payload["status"] in {"failed", "unavailable"} or int(payload["recordCount"] or 0) <= 0:
            raise ValueError(
                f"catalog replica is not serving a completed generation "
                f"(status={payload['status']!r}, records={payload['recordCount']!r})"
            )
    elif probe.name == "capabilities":
        required = {"oauth", "officialWrites", "devLogin", "issueReports"}
        missing = sorted(required - payload.keys())
        if status != HTTP_OK or missing:
            raise ValueError(f"capability contract is incomplete (HTTP {status}, missing={missing})")
        if payload["officialWrites"] is not payload["oauth"]:
            raise ValueError("official write availability disagrees with OAuth availability")
    elif probe.name == "write-guard":
        if status not in EXPECTED_WRITE_REFUSALS:
            raise ValueError(f"anonymous write was not rejected before mutation (HTTP {status})")
    return {"name": probe.name, "status": status}


def fetch(probe: Probe, base_url: str, timeout: float) -> tuple[int, bytes]:
    """Perform one probe while preserving expected HTTP error responses."""
    request = Request(
        urljoin(base_url.rstrip("/") + "/", probe.path.lstrip("/")),
        data=probe.body,
        method=probe.method,
        headers={"Accept": "application/json", "Content-Type": "application/json", **(probe.headers or {})},
    )
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - operator-supplied deployment URL
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()


def _fetch_json(probe: Probe, base_url: str, timeout: float) -> dict[str, Any]:
    status, raw = fetch(probe, base_url, timeout)
    if status != HTTP_OK:
        raise ValueError(f"{probe.name} returned HTTP {status}")
    return _json_object(raw, probe.name)


def _mcp(base_url: str, timeout: float, method: str, **params: Any) -> dict[str, Any]:
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": MCP_VERSION,
        "Mcp-Method": method,
    }
    if method == "resources/read":
        headers["Mcp-Name"] = params["uri"]
    params["_meta"] = {
        "io.modelcontextprotocol/protocolVersion": MCP_VERSION,
        "io.modelcontextprotocol/clientInfo": {"name": "Toolhub release smoke", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {"extensions": {SKILL_EXTENSION: {}}},
    }
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    payload = _fetch_json(Probe(method, "/mcp", "POST", body, headers), base_url, timeout)
    result = payload.get("result")
    if payload.get("jsonrpc") != "2.0" or payload.get("id") != 1 or not isinstance(result, dict):
        raise ValueError(f"{method} failed its JSON-RPC result contract")
    return result


def _skill_reference(base_url: str, timeout: float) -> tuple[str, str]:
    probe = Probe("skill catalog", f"/v1/catalog/artifacts/?artifact_type=skill&q={SKILL_NAME}")
    rows = _fetch_json(probe, base_url, timeout).get("results")
    if not isinstance(rows, list):
        raise ValueError("the skill catalog did not return a result list")
    artifacts = [row.get("evolved") for row in rows if isinstance(row, dict) and row.get("name") == SKILL_NAME]
    evolved = next(
        (item for item in artifacts if isinstance(item, dict) and item.get("artifact_id") == SKILL_ARTIFACT_ID), {}
    )
    mcp = evolved.get("mcp")
    uri = mcp.get("resource_uri", "") if isinstance(mcp, dict) else ""
    digest = evolved.get("content_sha256")
    if evolved.get("artifact_type") != "skill" or not isinstance(uri, str):
        raise ValueError("the skill catalog has no published Toolhub Discovery reference")
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or not uri.startswith("skill://toolhub-evolved/")
        or not uri.endswith(f"/{digest}/{SKILL_NAME}/SKILL.md")
    ):
        raise ValueError("the published skill reference is incomplete")
    return uri, digest


def _resource_bytes(result: dict[str, Any], uri: str) -> bytes:
    contents = result.get("contents", [])
    if len(contents) != 1 or contents[0].get("uri") != uri:
        raise ValueError("resources/read did not resolve exactly one file at its published URI")
    content = contents[0]
    if isinstance(content.get("text"), str):
        return content["text"].encode()
    if isinstance(content.get("blob"), str):
        return base64.b64decode(content["blob"], validate=True)
    raise ValueError("resources/read did not return text or binary content")


def verify_published_skill(base_url: str, timeout: float) -> dict[str, Any]:
    """Follow a public catalog reference and verify the whole shipped skill bundle."""
    uri, bundle_digest = _skill_reference(base_url, timeout)
    discovered = _mcp(base_url, timeout, "server/discover")
    capability = discovered.get("capabilities", {}).get("extensions", {})
    versions = discovered.get("supportedVersions")
    if not isinstance(versions, list) or MCP_VERSION not in versions:
        raise ValueError("MCP discovery does not advertise the expected protocol version")
    if SKILL_EXTENSION not in capability:
        raise ValueError("MCP discovery does not advertise the expected Skills extension")

    result = _mcp(base_url, timeout, "skills/get", uri=uri)
    skill = result.get("skill", {})
    resources = skill.get("resources")
    if (
        skill.get("uri") != uri
        or skill.get("frontmatter", {}).get("name") != SKILL_NAME
        or not isinstance(resources, list)
        or result.get("resultType") != "complete"
        or not isinstance(result.get("ttlMs"), int)
        or result.get("cacheScope") != "public"
    ):
        raise ValueError("skills/get did not return the published skill and file manifest")
    manifest = {entry["uri"]: entry for entry in resources}
    files = []
    root_uri = uri.removesuffix("SKILL.md")
    for path in sorted(path for path in SKILL_ROOT.rglob("*") if path.is_file()):
        relative = path.relative_to(SKILL_ROOT).as_posix()
        file_uri = root_uri + relative
        expected = path.read_bytes()
        digest = "sha256:" + hashlib.sha256(expected).hexdigest()
        entry = manifest.get(file_uri, {})
        if entry.get("digest") != digest or entry.get("size") != len(expected):
            raise ValueError(f"skill manifest does not match the deployed file {relative}")
        actual = _resource_bytes(_mcp(base_url, timeout, "resources/read", uri=file_uri), file_uri)
        if actual != expected:
            raise ValueError(f"resources/read content differs from the deployed file {relative}")
        files.append({"path": relative, "size": len(expected), "digest": digest})

    encoded_manifest = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    if not files or len(files) != len(resources) or hashlib.sha256(encoded_manifest).hexdigest() != bundle_digest:
        raise ValueError("the published skill bundle digest or file inventory differs from the deployed bundle")
    return {"name": "mcp-skill-provider", "status": HTTP_OK, "uri": uri, "files": len(files)}


def run(base_url: str, timeout: float) -> list[dict[str, Any]]:
    """Run the complete smoke contract, raising on the first unsafe response."""
    results = [validate_probe(probe, *fetch(probe, base_url, timeout)) for probe in PROBES]
    return [*results, verify_published_skill(base_url, timeout)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args()
    try:
        results = run(args.base_url, args.timeout)
    except (OSError, ValueError) as exc:
        print(f"post-deploy smoke failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, "baseUrl": args.base_url, "probes": results}, separators=(",", ":")))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    raise SystemExit(main())
