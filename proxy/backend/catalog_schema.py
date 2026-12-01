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

PATHS = {
    f"{BASE_PATH}/": _read("catalogIndex", "List public catalog endpoints.", JSON_OBJECT),
    f"{BASE_PATH}/schema/": _read("catalogSchema", "Read the Evolved catalog OpenAPI document.", JSON_OBJECT),
    f"{BASE_PATH}/health/": _read("catalogHealth", "Read replica freshness and generation status.", REPLICA),
    f"{BASE_PATH}/search/tools/": _read(
        "searchTools",
        "Search the local tool catalog.",
        {"allOf": [PAGE, FACETS]},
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
        JSON_OBJECT,
        (_path("name", "Exact tool name."),),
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
