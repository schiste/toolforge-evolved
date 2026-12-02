# SPDX-License-Identifier: GPL-3.0-or-later
"""Parse bounded, JSON-compatible YAML from an untrusted skill header."""

import json
from typing import Any

import yaml

MAX_HEADER_BYTES = 64 * 1024
MAX_YAML_DEPTH = 24


class FrontmatterError(ValueError):
    """The skill header could not be read as a safe metadata mapping."""


def _fail(reason: str) -> None:
    raise FrontmatterError(reason)


def _yaml_values(loader: yaml.SafeLoader, node: yaml.MappingNode) -> dict:
    pairs = loader.construct_pairs(node, deep=True)
    if any(not isinstance(key, str) or not key for key, _value in pairs) or len(dict(pairs)) != len(pairs):
        _fail("YAML keys must be unique non-empty strings")
    return dict(pairs)


class _FrontmatterLoader(yaml.SafeLoader):
    """Safe YAML mappings with dates preserved as authored strings."""


_FrontmatterLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _yaml_values)
_FrontmatterLoader.add_constructor("tag:yaml.org,2002:timestamp", _FrontmatterLoader.construct_scalar)


def _validate_events(header: str) -> None:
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


def parse(text: str) -> dict[str, Any]:
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        _fail("SKILL.md must start with YAML frontmatter")
    try:
        end = lines.index("---", 1)
    except ValueError as exc:
        msg = "SKILL.md frontmatter is not closed"
        raise FrontmatterError(msg) from exc
    header = "\n".join(lines[1:end])
    if len(header.encode()) > MAX_HEADER_BYTES:
        _fail("frontmatter exceeds size limit")
    try:
        _validate_events(header)
        metadata = yaml.load(header, Loader=_FrontmatterLoader)  # noqa: S506 - subclasses SafeLoader
        json.dumps(metadata, allow_nan=False)
    except FrontmatterError:
        raise
    except (ValueError, TypeError, yaml.YAMLError) as exc:
        msg = "SKILL.md has invalid YAML frontmatter"
        raise FrontmatterError(msg) from exc
    if not isinstance(metadata, dict):
        _fail("SKILL.md frontmatter must be a mapping")
    return metadata
