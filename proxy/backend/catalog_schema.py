# SPDX-License-Identifier: GPL-3.0-or-later
"""OpenAPI contract for request-safe public catalog reads."""

from backend import catalog_read, facet_names

BASE_PATH = "/v1/catalog"
JSON_OBJECT = {"type": "object"}


def _query(name: str, kind: str, description: str, **constraints: object) -> dict:
    return {"name": name, "in": "query", "description": description, "schema": {"type": kind, **constraints}}


def _path(name: str, description: str) -> dict:
    return {"name": name, "in": "path", "required": True, "description": description, "schema": {"type": "string"}}


def _read(operation: str, summary: str, model: dict, parameters: tuple = (), *, named: bool = False) -> dict:
    responses = {
        "200": {"description": summary, "content": {"application/json": {"schema": model}}},
    }
    if named:
        responses["404"] = {"description": "No matching public record."}
    return {
        "get": {"operationId": operation, "summary": summary, "parameters": list(parameters), "responses": responses}
    }


PAGING = (
    _query(
        "page", "integer", "Page number, starting at one.", minimum=1, default=1, maximum=catalog_read.MAX_PAGE_NUMBER
    ),
    _query(
        "page_size",
        "integer",
        "Records per page.",
        minimum=1,
        default=catalog_read.DEFAULT_PAGE_SIZE,
        maximum=catalog_read.MAX_PAGE_SIZE,
    ),
)
SEARCH_FILTERS = (
    _query("q", "string", "Match words in names, titles, keywords, or descriptions."),
    _query("include_archived", "boolean", "Include archived tools.", default=False),
    _query("status", "string", "Comma-separated active, deprecated, or experimental status values."),
    *(
        _query(f"{facet}__term", "array", "Match one of these values for this facet.", items={"type": "string"})
        for facet in facet_names.CATALOG_PUBLIC_TO_STORAGE
    ),
)
PAGE = {"$ref": "#/components/schemas/Page"}
REPLICA = {"$ref": "#/components/schemas/Replica"}
FACETS = {"type": "object", "properties": {"facets": JSON_OBJECT, "canonical": {"type": "boolean"}}}
ARTIFACT = {"$ref": "#/components/schemas/Artifact"}
TOOL = {"$ref": "#/components/schemas/Tool"}

PATHS = {
    f"{BASE_PATH}/": _read("catalogIndex", "List public catalog endpoints.", JSON_OBJECT),
    f"{BASE_PATH}/schema/": _read("catalogSchema", "Read the Evolved catalog OpenAPI document.", JSON_OBJECT),
    f"{BASE_PATH}/health/": _read("catalogHealth", "Read replica freshness and generation status.", REPLICA),
    f"{BASE_PATH}/search/tools/": _read(
        "searchTools",
        "Search the local tool catalog.",
        {"allOf": [PAGE, FACETS, {"properties": {"results": {"type": "array", "items": TOOL}}}]},
        (
            *SEARCH_FILTERS,
            *PAGING,
            _query(
                "ordering",
                "string",
                "Sort by relevance, name, or modification date.",
                enum=["-score", "name", "modified_date", "-modified_date"],
            ),
            _query("view", "string", "Return the compact card representation.", enum=["card"]),
            _query("include_facets", "boolean", "Include matching facet counts.", default=True),
        ),
    ),
    f"{BASE_PATH}/search/facets/": _read("searchFacets", "Read matching catalog facet counts.", FACETS, SEARCH_FILTERS),
    f"{BASE_PATH}/tools/{{name}}/": _read(
        "getTool",
        "Read a canonical tool record.",
        TOOL,
        (_path("name", "Exact tool name."),),
        named=True,
    ),
    catalog_read.ARTIFACTS_PATH: _read(
        "searchArtifacts",
        "Browse approved public artifact snapshots, including skills without a linked Toolhub record.",
        {"$ref": "#/components/schemas/ArtifactPage"},
        (
            *PAGING,
            _query("q", "string", "Match all query words in the artifact name, description, or frontmatter."),
            _query("artifact_type", "string", "Filter by Evolved artifact type.", enum=["skill"]),
            _query("tool", "string", "Filter by the exact linked canonical Toolhub tool name."),
            _query("source", "string", "Filter by source ID."),
            _query("license", "string", "Filter by authored license."),
            _query("compatibility", "string", "Filter by authored compatibility."),
        ),
    ),
    f"{catalog_read.ARTIFACTS_PATH}{{artifact_id}}/": _read(
        "getArtifact",
        "Read an approved public artifact snapshot.",
        ARTIFACT,
        (_path("artifact_id", "Exact stable Evolved artifact ID."),),
        named=True,
    ),
    f"{BASE_PATH}/lists/": _read(
        "listCollections",
        "Browse published lists.",
        PAGE,
        (*PAGING, _query("featured", "boolean", "Restrict results to featured lists.")),
    ),
    f"{BASE_PATH}/lists/{{id}}/": _read(
        "getCollection",
        "Read one published list.",
        JSON_OBJECT,
        (_path("id", "List identifier."),),
        named=True,
    ),
    f"{BASE_PATH}/recent/": _read("listRecentChanges", "Read public catalog activity.", PAGE, PAGING),
    f"{BASE_PATH}/ui/home/": _read("catalogHome", "Read the home catalog overview.", JSON_OBJECT),
}

OPENAPI = {
    "openapi": "3.0.3",
    "info": {
        "title": "Toolhub Evolved Catalog API",
        "version": "1.0.0",
        "description": "Public reads from the synchronized Toolhub Evolved catalog.",
    },
    "servers": [{"url": "/"}],
    "paths": PATHS,
    "components": {
        "schemas": {
            "Tool": {
                "type": "object",
                "properties": {
                    "security_risk": {
                        "type": "object",
                        "description": "Advisory screening of the sampled revision. Detail includes findings.",
                        "properties": {
                            "status": {"type": "string", "enum": ["signals_found", "no_signals_in_sample"]},
                            "revision": {"type": "string"},
                            "policy": {"type": "string"},
                            "skillPolicy": {"type": "string"},
                            "findingCount": {"type": "integer"},
                            "coverage": {"type": "object"},
                            "findings": {"type": "array", "items": {"type": "object"}},
                        },
                    },
                    "related_artifacts": {
                        "type": "array",
                        "items": ARTIFACT,
                        "description": "Approved public snapshots with an explicit relationship to this tool.",
                    },
                },
            },
            "Artifact": {
                "type": "object",
                "required": ["name", "description", "tool_names", "evolved"],
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "tool_names": {"type": "array", "items": {"type": "string"}},
                    "evolved": {
                        "type": "object",
                        "properties": {
                            "artifact_type": {"type": "string", "enum": ["skill"]},
                            "artifact_id": {"type": "string"},
                            "source": JSON_OBJECT,
                            "revision": {"type": "string"},
                            "content_sha256": {"type": "string"},
                            "visibility": {"type": "string", "enum": ["public"]},
                            "review_status": {"type": "string", "enum": ["approved"]},
                            "analysis": JSON_OBJECT,
                            "skill": JSON_OBJECT,
                            "mcp": {
                                "type": "object",
                                "properties": {
                                    "ready": {"type": "boolean"},
                                    "resource_uri": {
                                        "type": "string",
                                        "description": "Exact versioned URI for MCP skills/get and resources/read.",
                                    },
                                },
                            },
                        },
                    },
                },
            },
            "ArtifactPage": {
                "type": "object",
                "required": ["count", "next", "previous", "results"],
                "properties": {
                    "count": {"type": "integer"},
                    "next": {"type": "string", "nullable": True},
                    "previous": {"type": "string", "nullable": True},
                    "results": {"type": "array", "items": ARTIFACT},
                },
            },
            "Page": {
                "type": "object",
                "required": ["count", "next", "previous", "results", "replica"],
                "properties": {
                    "count": {"type": "integer"},
                    "next": {"type": "string", "nullable": True},
                    "previous": {"type": "string", "nullable": True},
                    "results": {"type": "array", "items": JSON_OBJECT},
                    "replica": REPLICA,
                },
            },
            "Replica": {
                "type": "object",
                "properties": {
                    "source": {"type": "string"},
                    "upstreamOnRequest": {"type": "boolean"},
                    "status": {"type": "string"},
                    "recordCount": {"type": "integer"},
                    "generation": {"type": "integer"},
                    "lastSuccessAt": {"type": "string"},
                    "lastCompletedAt": {"type": "string"},
                    "ageSeconds": {"type": "integer", "nullable": True},
                    "stale": {"type": "boolean"},
                    "lastError": {"type": "string"},
                },
            },
        },
    },
}


def endpoint_index() -> dict:
    return {path: operations["get"]["summary"] for path, operations in PATHS.items() if "{" not in path}
