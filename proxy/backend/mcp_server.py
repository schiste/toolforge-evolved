# SPDX-License-Identifier: GPL-3.0-or-later
"""Stateless streamable-HTTP MCP endpoint for catalog discovery.

Implements the Model Context Protocol directly as one JSON-RPC 2.0 POST
endpoint returning plain JSON. Native Flask rather than the official MCP SDK:
the SDK emits ASGI apps and this service runs under Toolforge's WSGI
webservice, so the SDK would force a second deployable.

Speaks both the 2026-07-28 stateless revision (server/discover, _meta) and
the legacy initialize-handshake revisions still used by deployed clients;
the tools/prompts method shapes are identical across them and the newer
response fields are additive. No sessions are ever issued, which is valid
stateless behavior in every supported revision.
"""

import base64
import binascii
import hashlib
import json
import logging
from collections.abc import Callable
from typing import Any

from flask import Blueprint, Response, jsonify, request

from backend import canonical_tools, catalog_read, db, facet_names, security, skill_catalog, skill_snapshots, v1_facets
from backend import tool_facets as facets_backend

mcp_bp = Blueprint("mcp", __name__)
DOCS_PATH = "/mcp-server"

SERVER_INFO = {"name": "toolhub-evolved", "version": "1.0.0"}
CURRENT_PROTOCOL_VERSION = "2026-07-28"
# Legacy initialize-handshake revisions this endpoint accepts; newest first.
# The subset of the protocol used here (tools + prompts over streamable HTTP,
# plain JSON, no sessions) is wire-identical across them.
LEGACY_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
SUPPORTED_PROTOCOL_VERSIONS = (CURRENT_PROTOCOL_VERSION, *LEGACY_PROTOCOL_VERSIONS)
# MCP negotiation guidance: when the client's requested version is unknown,
# answer with the newest we support.
DEFAULT_LEGACY_VERSION = LEGACY_PROTOCOL_VERSIONS[0]
# Browser origins allowed to call the endpoint. Programmatic MCP clients send
# no Origin header and are always allowed; anything else is DNS-rebinding
# surface and gets 403 (spec: servers MUST validate Origin).
ALLOWED_ORIGINS = frozenset({"https://toolhub-evolved.toolforge.org"})
# Freshness hints for 2026-07-28 list caching; the catalog changes on the
# 15-minute sync cadence, so half that keeps clients comfortably current.
LIST_TTL_MS = 7 * 60 * 1000

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
HEADER_MISMATCH = -32020
UNSUPPORTED_PROTOCOL_VERSION = -32022

_log = logging.getLogger(__name__)

# The serializer truncates at canonical_tools.MAX_QUERY_NAMES (=50 today,
# canonical_tools.py:23,294); exceeding it yields husk records with empty
# titles, so both the clamp and the advertised schema maxima derive from it.
_MAX_TOOL_RESULTS = canonical_tools.MAX_QUERY_NAMES


class _ParamError(ValueError):
    """Handler-raised for malformed params; mapped to -32602."""


class _ToolError(ValueError):
    """Tool-execution failure surfaced to the calling LLM via isError."""


def _error(
    req_id: Any,  # noqa: ANN401
    code: int,
    message: str,
    status: int = 200,
    *,
    data: dict[str, Any] | None = None,
) -> tuple[Response, int]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return jsonify({"jsonrpc": "2.0", "id": req_id, "error": error}), status


def _result(req_id: Any, result: dict[str, Any]) -> Response:  # noqa: ANN401
    if request.headers.get("MCP-Protocol-Version") == CURRENT_PROTOCOL_VERSION:
        result.setdefault("_meta", {})["io.modelcontextprotocol/serverInfo"] = SERVER_INFO
    return jsonify({"jsonrpc": "2.0", "id": req_id, "result": result})


def _capabilities(*, discover: bool) -> dict[str, Any]:
    """Return the additive base and skills capabilities advertised to clients."""
    tools = {"listChanged": False} if discover else {}
    prompts = {"listChanged": False} if discover else {}
    return {
        "tools": tools,
        "prompts": prompts,
        "resources": {"subscribe": False, "listChanged": False},
        "extensions": {skill_catalog.SKILLS_EXTENSION: {"directoryRead": False}},
    }


def _initialize(params: dict[str, Any]) -> dict[str, Any]:
    requested = str(params.get("protocolVersion") or "")
    negotiated = requested if requested in LEGACY_PROTOCOL_VERSIONS else DEFAULT_LEGACY_VERSION
    return {
        "protocolVersion": negotiated,
        "capabilities": _capabilities(discover=False),
        "serverInfo": SERVER_INFO,
    }


def _server_discover(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "resultType": "complete",
        "supportedVersions": list(SUPPORTED_PROTOCOL_VERSIONS),
        "ttlMs": LIST_TTL_MS,
        "cacheScope": "public",
        # Keep the draft discovery fields for clients using the earlier wire shape.
        "protocolVersion": CURRENT_PROTOCOL_VERSION,
        "capabilities": _capabilities(discover=True),
        "serverInfo": SERVER_INFO,
    }


_READ_ONLY_TOOL_ANNOTATIONS: dict[str, bool] = {
    "readOnlyHint": True,
    "idempotentHint": True,
    "openWorldHint": False,
}


_TOOL_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "name": "search_tools",
        "annotations": dict(_READ_ONLY_TOOL_ANNOTATIONS),
        "description": (
            "Any word can match. Tools matching every word rank first. Title matches outrank "
            "keyword and description matches. Use 2-3 distinctive words and judge the first page. "
            "Common words broaden the results. Searches the local Wikimedia catalog, including "
            "gadgets and user scripts. The separate artifacts list matches approved Skills by all words. "
            "A tool's related_artifacts list gives approved Skill references. Follow evolved.mcp.resource_uri "
            "with skills/get or resources/read for the exact snapshot."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Use 2-3 distinctive words. Quotation marks still use word matching.",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOOL_RESULTS, "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "facet_tools",
        "annotations": dict(_READ_ONLY_TOOL_ANNOTATIONS),
        "description": (
            "Find tools by verified technical signals extracted from their source code: "
            "dependency (package name, optionally ecosystem-prefixed like 'pypi:pywikibot'), "
            "api (one of: mediawiki-action-api, wikibase-api, wikidata-query-service, "
            "mediawiki-rest-api, toolforge, commons-upload), detected_technology (a language "
            "detected in source, e.g. 'python'). The legacy technology alias has the same "
            "detected meaning. Filters AND together. These three are DETECTED "
            "from source code, so they cover only tools with a scanned repository — check the "
            "returned coverage field; an empty result is not proof that no such tool exists. "
            "Catalog metadata filters include declared_technology, tool_type (e.g. 'bot', 'web app'), "
            "keyword, wiki, license, ui_language, task, and audience. Records may have gaps in these "
            "fields, especially task and audience. Use text search alongside facets to find tools "
            "with sparse metadata."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dependency": {"type": "array", "items": {"type": "string"}},
                "api": {"type": "array", "items": {"type": "string"}},
                "detected_technology": {"type": "array", "items": {"type": "string"}},
                "technology": {
                    "type": "array",
                    "items": {"type": "string"},
                    "deprecated": True,
                    "description": "Legacy alias for detected_technology",
                },
                "declared_technology": {"type": "array", "items": {"type": "string"}},
                "tool_type": {"type": "array", "items": {"type": "string"}},
                "keyword": {"type": "array", "items": {"type": "string"}},
                "wiki": {"type": "array", "items": {"type": "string"}},
                "license": {"type": "array", "items": {"type": "string"}},
                "task": {"type": "array", "items": {"type": "string"}},
                "audience": {"type": "array", "items": {"type": "string"}},
                "ui_language": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_TOOL_RESULTS, "default": 25},
            },
        },
    },
    {
        "name": "list_facet_values",
        "annotations": dict(_READ_ONLY_TOOL_ANNOTATIONS),
        "description": (
            "List the top 100 values for a facet by tool count. Pass value to check an exact "
            "term, including rare values outside the top 100. Detected types (scanned repos): "
            "dependency, api, detected_technology (technology is a legacy alias). Catalog types: "
            "declared_technology, tool_type, keyword, wiki, license, ui_language, task, and audience."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {"type": "string"},
                "value": {"type": "string", "description": "Optional exact facet term, case-insensitive."},
            },
            "required": ["type"],
        },
    },
    {
        "name": "get_tool",
        "annotations": dict(_READ_ONLY_TOOL_ANNOTATIONS),
        "description": (
            "Fetch one tool's full canonical Toolhub record by exact tool name, plus any approved "
            "Skill snapshot references in related_artifacts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
)


def _limit_from(arguments: dict[str, Any], default: int) -> int:
    try:
        return max(1, min(_MAX_TOOL_RESULTS, int(arguments.get("limit") or default)))
    except (TypeError, ValueError):
        return default


def _artifact_reference(artifact: dict[str, Any]) -> dict[str, Any]:
    """Return the identity and MCP resource URI of an approved snapshot."""
    evolved = artifact["evolved"]
    return {
        "name": artifact["name"],
        "description": artifact["description"],
        "evolved": {
            field: evolved[field] for field in ("artifact_type", "artifact_id", "revision", "content_sha256", "mcp")
        },
    }


def _tool_search_tools(arguments: dict[str, Any]) -> dict[str, Any]:
    """Search the request-safe local catalog replica."""
    query = str(arguments.get("query") or "").strip()
    if not query:
        msg = "query must be a non-empty string"
        raise _ToolError(msg)
    limit = _limit_from(arguments, 10)
    payload = catalog_read.search_payload({"q": query, "page_size": limit, "include_facets": "false"})
    results = payload.get("results") if isinstance(payload, dict) else None
    matching = {str(r["name"]): r for r in (results or []) if isinstance(r, dict) and r.get("name")}
    tools = v1_facets.tool_summaries(list(matching), matched_by_tool={})
    for tool in tools:
        related = matching[tool["name"]].get("related_artifacts", [])
        if related:
            tool["related_artifacts"] = [_artifact_reference(artifact) for artifact in related[:limit]]
    artifacts = catalog_read.artifact_search_payload({"q": query, "page_size": limit})["results"]
    # "returned", not "total": a capped page labeled "total" reads as
    # "only N tools exist" to an LLM.
    return {
        "tools": tools,
        "returned": len(tools),
        "artifacts": [_artifact_reference(artifact) for artifact in artifacts],
    }


def _tool_facet_tools(arguments: dict[str, Any]) -> dict[str, Any]:
    raw_by_param: dict[str, list[Any]] = {}
    for param in v1_facets.FILTER_PARAMS:
        raw_values = arguments.get(param)
        if raw_values is None:
            continue
        if not isinstance(raw_values, list):
            # LLM callers routinely send a bare string where the schema
            # says array. Wrap it instead of dropping the filter — a
            # dropped filter silently widens the AND, the one failure
            # mode this surface must never have.
            raw_values = [raw_values]
        raw_by_param[param] = raw_values
    with db.session_scope() as s:
        # Same normalization as the REST route, including the rule that an
        # unknown value is a filter that matches nothing, not an invalid
        # request.
        filters, _ = v1_facets.normalized_filters(s, raw_by_param)
        if not filters:
            msg = (
                "supply at least one filter: dependency, api, detected_technology "
                "(or legacy technology), declared_technology, tool_type, keyword, "
                "wiki, license, ui_language, task, or audience"
            )
            raise _ToolError(msg)
        matches = facets_backend.tools_matching_facets(s, filters, limit=_limit_from(arguments, 25))
        total = facets_backend.count_matching(s, filters)
    disclosed = v1_facets.cached_coverage()
    matched_by_tool = {m.tool_name: m.matched for m in matches}
    return {
        "tools": v1_facets.tool_summaries([m.tool_name for m in matches], matched_by_tool=matched_by_tool),
        "total": total,
        "coverage": disclosed,
    }


def _tool_list_facet_values(arguments: dict[str, Any]) -> dict[str, Any]:
    public_type = str(arguments.get("type") or "").strip().casefold()
    facet_type = facet_names.to_storage(public_type)
    if facet_type is None:
        valid_types = ", ".join(sorted(v1_facets.FILTER_PARAMS))
        msg = f"type must be one of: {valid_types}"
        raise _ToolError(msg)
    if "value" in arguments:
        value = arguments["value"]
        if not isinstance(value, str) or not value.strip():
            msg = "value must be a non-empty string"
            raise _ToolError(msg)
        with db.session_scope() as s:
            values = facets_backend.facet_value_counts(s, facet_type, limit=1, value=value)
        listing = {"values": values, "totalValues": len(values)}
    else:
        listing = v1_facets.cached_facet_values(facet_type, limit=facets_backend.DEFAULT_VALUE_RESULTS)
    return {"type": public_type, **listing, "coverage": v1_facets.cached_coverage()}


def _tool_get_tool(arguments: dict[str, Any]) -> dict[str, Any]:
    name = str(arguments.get("name") or "").strip()
    if not name:
        msg = "name must be a non-empty string"
        raise _ToolError(msg)
    records = canonical_tools.tools_by_name([name])
    if name not in records:
        msg = f"no canonical tool named {name!r}; names are exact and case-sensitive"
        raise _ToolError(msg)
    record = records[name]
    related = catalog_read.related_artifacts_for_tool(name)
    if related:
        record["related_artifacts"] = [_artifact_reference(artifact) for artifact in related[:_MAX_TOOL_RESULTS]]
    return record


_TOOL_HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "search_tools": _tool_search_tools,
    "facet_tools": _tool_facet_tools,
    "list_facet_values": _tool_list_facet_values,
    "get_tool": _tool_get_tool,
}


def _tools_list(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "resultType": "complete",
        "tools": list(_TOOL_DEFINITIONS),
        "ttlMs": LIST_TTL_MS,
        "cacheScope": "public",
    }


def _tools_call(params: dict[str, Any]) -> dict[str, Any]:
    name = str(params.get("name") or "")
    handler = _TOOL_HANDLERS.get(name)
    if handler is None:
        msg = f"unknown tool: {name}"
        raise _ParamError(msg)
    arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    try:
        payload = handler(arguments)
    except _ToolError as exc:
        return {
            "resultType": "complete",
            "content": [{"type": "text", "text": str(exc)}],
            "isError": True,
        }
    return {
        "resultType": "complete",
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": False,
    }


def _validate_mcp_request() -> tuple[dict[str, Any], str, Any] | tuple[Response, int, None]:
    """Validate an MCP request and return (body, method, req_id) or error response."""
    origin = request.headers.get("Origin")
    if origin and origin not in ALLOWED_ORIGINS:
        return _error(None, INVALID_REQUEST, "origin not allowed", status=403), None, None
    if security.mcp_rate_limited(request.remote_addr):
        return _error(None, -32000, "rate limited, retry later", status=429), None, None
    try:
        body = request.get_json(force=True)
    except Exception:  # noqa: BLE001 - any unparseable body is the same protocol error
        return _error(None, PARSE_ERROR, "request body is not valid JSON"), None, None
    if isinstance(body, list):
        return _error(None, INVALID_REQUEST, "batch requests are not supported", status=400), None, None
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not body.get("method"):
        return _error(None, INVALID_REQUEST, "expected a JSON-RPC 2.0 request object"), None, None
    method = str(body["method"])
    req_id = body.get("id")
    return body, method, req_id


def _modern_request_error(body: dict, method: str) -> tuple[Response, int] | None:
    params = body.get("params")
    params = params if isinstance(params, dict) else {}
    meta = params.get("_meta")
    meta = meta if isinstance(meta, dict) else {}
    prefix = "io.modelcontextprotocol/"
    header = request.headers.get("MCP-Protocol-Version")
    version = meta.get(prefix + "protocolVersion")
    if (
        version is None
        and header in (None, *LEGACY_PROTOCOL_VERSIONS)
        and method not in {"skills/get", "skills/list", "server/discover"}
    ):
        return None
    req_id = body.get("id")
    if header is None or version != header or request.headers.get("Mcp-Method") != method:
        return _error(req_id, HEADER_MISMATCH, "MCP headers differ from request body or are missing", status=400)
    if version != CURRENT_PROTOCOL_VERSION:
        return _error(
            req_id,
            UNSUPPORTED_PROTOCOL_VERSION,
            "unsupported protocol version",
            status=400,
            data={"requested": version, "supported": list(SUPPORTED_PROTOCOL_VERSIONS)},
        )
    if not isinstance(meta.get(prefix + "clientCapabilities"), dict):
        return _error(req_id, INVALID_PARAMS, "modern requests require clientCapabilities", status=400)
    info_key = prefix + "clientInfo"
    info = meta.get(info_key)
    if info_key in meta and (
        not isinstance(info, dict) or not isinstance(info.get("name"), str) or not isinstance(info.get("version"), str)
    ):
        return _error(req_id, INVALID_PARAMS, "clientInfo must contain a name and version", status=400)
    problem = _name_header_error(method, params)
    return _error(req_id, HEADER_MISMATCH, problem, status=400) if problem is not None else None


def _name_header_error(method: str, params: dict) -> str | None:
    if method in {"tools/call", "prompts/get", "resources/read"}:
        name = request.headers.get("Mcp-Name")
        if name is not None and name.startswith("=?base64?") and name.endswith("?="):
            try:
                name = base64.b64decode(name[9:-2], validate=True).decode()
            except (binascii.Error, UnicodeError):
                return "invalid Mcp-Name encoding"
        field = "uri" if method == "resources/read" else "name"
        if name is None or name != params.get(field):
            return "Mcp-Name differs from request body or is missing"
    return None


@mcp_bp.route("/mcp", methods=["POST"])
def mcp_endpoint() -> Response | tuple[Response, int]:
    """Dispatch one self-contained JSON-RPC request."""
    result = _validate_mcp_request()
    if result[1] is None:  # Validation error
        return result[0]  # type: ignore[return-value]
    body, method, req_id = result
    problem = _modern_request_error(body, method)
    if problem is not None:
        return problem
    return _dispatch(body, method, req_id)


def _dispatch(body: dict, method: str, req_id: Any) -> Response | tuple[Response, int]:  # noqa: ANN401
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    if method.startswith("notifications/"):
        return Response(status=202)
    handler = _METHODS.get(method)
    if handler is None:
        return _error(
            req_id,
            METHOD_NOT_FOUND,
            f"unknown method: {method}",
            status=404 if request.headers.get("MCP-Protocol-Version") == CURRENT_PROTOCOL_VERSION else 200,
        )
    try:
        return _result(req_id, handler(params))
    except _ParamError as exc:
        return _error(req_id, INVALID_PARAMS, str(exc))
    except Exception:  # noqa: BLE001 - MCP clients need a JSON-RPC object, not Flask's HTML 500
        _log.exception("MCP method %s failed", method)
        return _error(req_id, INTERNAL_ERROR, "internal error")


@mcp_bp.route("/mcp", methods=["GET"])
def mcp_endpoint_docs() -> tuple[Response, int]:
    """Keep the transport 405 while pointing browser visitors to its guide."""
    body = jsonify(
        {
            "error": "this endpoint speaks MCP over POST and offers no SSE stream",
            "documentation": DOCS_PATH,
        }
    )
    body.headers["Allow"] = "POST"
    return body, 405


_PRIOR_ART_PROMPT = (
    "You are evaluating a greenfield tool idea for the Wikimedia ecosystem.\n\n"
    "## The Idea\n\n"
    "{project_description}\n\n"
    "## Your task\n\n"
    "Determine whether this idea already exists as a tool in Wikimedia's ecosystem, "
    "whether it is too similar to existing tools to justify, or whether it is "
    "genuinely novel and differentiated.\n\n"
    "You have three catalog-discovery tools available:\n\n"
    "1. **search_tools(query, limit=10)**: Relevance-ranked word search across the "
    "full catalog of Wikimedia tools, gadgets and user scripts. Any word can match; "
    "tools containing every word rank first, and a word in the title outranks the "
    "same word in the description. Keep queries short and distinctive (2-3 content "
    "words), run several with different vocabulary, and judge by the first page "
    "rather than the count.\n\n"
    "2. **facet_tools(dependency=[], api=[], detected_technology=[], "
    "declared_technology=[], tool_type=[], keyword=[], wiki=[], license=[], "
    "ui_language=[], task=[], audience=[], limit=25)**: Find tools by technical "
    "signals (detected packages, APIs, and languages) or catalog metadata. "
    "The legacy `technology` parameter remains an alias for `detected_technology`. "
    "Check the returned `coverage` field — an empty detected result may reflect "
    "limited repository scanning. Catalog metadata can also have gaps, so combine "
    "facet filters with text search, especially for keywords, tasks and audiences.\n\n"
    "3. **list_facet_values(type, value)**: List the top facet values by tool count "
    "before calling facet_tools. Pass value to check an exact term outside that list. "
    "Canonical public types: dependency, api, "
    "detected_technology (detected in scanned repos), declared_technology, "
    "tool_type, keyword, wiki, license, ui_language, task, and audience.\n\n"
    "## Methodology\n\n"
    "1. **Characterize** your idea in 2-3 alternate phrasings, predicting:\n"
    "   - Likely Wikimedia APIs it would call (mediawiki-action-api, wikibase-api, "
    "wikidata-query-service, mediawiki-rest-api, toolforge, commons-upload) or "
    '"none"\n'
    "   - Likely technology/language (python, javascript, php, etc.)\n"
    "   - Likely tool_type (bot, gadget, web app, library, etc.)\n\n"
    "2. **Retrieve** across both methods:\n"
    "   - Call **search_tools** once per phrasing (3+ calls if you have 3+ phrasings)\n"
    "   - Inspect `facet_tools` with filters for the predicted API, technology, and "
    "tool_type\n"
    "   - Call `list_facet_values` first if you don't know what values exist for a "
    "facet type\n\n"
    "3. **Report** in three sections:\n"
    "   - **Build / Reuse / Differentiate**: Name the closest existing tool(s), "
    "explain specific ways the idea is novel or an improvement, or confirm it "
    "duplicates an existing tool.\n"
    "   - **Adjacent Tools**: List other tools (from the same search/facet queries) "
    "that might be dependencies, reference implementations, or alternatives.\n"
    "   - **Recommended Stack** (if novel): Name adopted packages, libraries, or "
    "frameworks you found via facet_tools, ranked by how many tools already use them "
    "(the facet_tools response includes adoption counts).\n\n"
    "Always restate the `coverage` numbers returned by facet_tools. If a detected "
    "filter returns zero results, report 'no scanned tool matches [filter]'. For a "
    "catalog metadata filter, report 'no tool has matching metadata for [filter]'.\n\n"
    "## Start now\n\n"
    "Apply the methodology above. Report your findings in the three sections. Cite "
    "tool names and specific evidence."
)


_PROMPT_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "name": "prior-art-review",
        "description": "Prior-art review for a greenfield Wikimedia tool idea",
        "arguments": [
            {
                "name": "project_description",
                "description": "The greenfield tool idea, in a sentence or three",
                "required": True,
            }
        ],
    },
)


def _prompts_list(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "resultType": "complete",
        "prompts": list(_PROMPT_DEFINITIONS),
        "ttlMs": LIST_TTL_MS,
        "cacheScope": "public",
    }


def _prompts_get(params: dict[str, Any]) -> dict[str, Any]:
    name = str(params.get("name") or "")
    prompt_def = next((p for p in _PROMPT_DEFINITIONS if p["name"] == name), None)
    if prompt_def is None:
        msg = f"unknown prompt: {name}"
        raise _ParamError(msg)
    arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    for arg in prompt_def.get("arguments", []):
        if arg.get("required") and arg["name"] not in arguments:
            msg = f"required argument missing: {arg['name']}"
            raise _ParamError(msg)
    description = arguments.get("project_description", "")
    return {
        "resultType": "complete",
        "description": prompt_def["description"],
        "messages": [
            {
                "role": "user",
                "content": {"type": "text", "text": _PRIOR_ART_PROMPT.format(project_description=description)},
            }
        ],
    }


def _cursor_offset(params: dict[str, Any]) -> int:
    """Decode the deliberately opaque-as-enough integer page cursor."""
    raw = params.get("cursor")
    if raw in (None, ""):
        return 0
    msg = "cursor must be a non-negative page cursor"
    try:
        offset = int(str(raw), 10)
    except (TypeError, ValueError) as exc:
        raise _ParamError(msg) from exc
    if not 0 <= offset <= 2**31 - 1:
        raise _ParamError(msg)
    return offset


def _skill_page(params: dict[str, Any], *, files: bool) -> dict[str, Any]:
    offset = _cursor_offset(params)
    try:
        page_size = int(params.get("limit") or skill_catalog.MAX_SKILLS_PAGE)
    except (TypeError, ValueError):
        page_size = skill_catalog.MAX_SKILLS_PAGE
    page_size = max(1, min(skill_catalog.MAX_SKILLS_PAGE, page_size))
    read = skill_snapshots.list_files if files else skill_snapshots.list_skills
    with db.session_scope() as session:
        entries = read(session, offset, page_size + 1)
    result = {
        "resultType": "complete",
        "ttlMs": LIST_TTL_MS,
        "cacheScope": "public",
        "resources" if files else "skills": entries[:page_size],
    }
    if len(entries) > page_size:
        result["nextCursor"] = str(offset + page_size)
    return result


def _skills_list(params: dict[str, Any]) -> dict[str, Any]:
    return _skill_page(params, files=False)


def _skills_get(params: dict[str, Any]) -> dict[str, Any]:
    uri = params.get("uri")
    with db.session_scope() as session:
        skill = skill_snapshots.get_skill(session, uri) if isinstance(uri, str) else None
    if skill is None:
        msg = "unknown skill URI"
        raise _ParamError(msg)
    return {"resultType": "complete", "ttlMs": LIST_TTL_MS, "cacheScope": "public", "skill": skill}


def _resources_list(params: dict[str, Any]) -> dict[str, Any]:
    return _skill_page(params, files=True)


def _resources_read(params: dict[str, Any]) -> dict[str, Any]:
    uri = params.get("uri")
    with db.session_scope() as session:
        resource = skill_snapshots.read_file(session, uri) if isinstance(uri, str) else None
        if resource is None:
            msg = "unknown resource URI"
            raise _ParamError(msg)
        body = resource.body
        if len(body) != resource.size or "sha256:" + hashlib.sha256(body).hexdigest() != resource.digest:
            msg = "cached skill resource failed integrity verification"
            raise RuntimeError(msg)
        content = {"uri": resource.uri, "mimeType": resource.mime}
        if resource.mime.startswith("text/") or resource.mime == "application/json":
            content["text"] = body.decode("utf-8")
        else:
            content["blob"] = base64.b64encode(body).decode("ascii")
    return {"resultType": "complete", "contents": [content], "ttlMs": LIST_TTL_MS, "cacheScope": "public"}


_METHODS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "initialize": _initialize,
    "server/discover": _server_discover,
    "ping": lambda _params: {},
    "tools/list": _tools_list,
    "tools/call": _tools_call,
    "prompts/list": _prompts_list,
    "prompts/get": _prompts_get,
    "skills/list": _skills_list,
    "skills/get": _skills_get,
    "resources/list": _resources_list,
    "resources/read": _resources_read,
}
