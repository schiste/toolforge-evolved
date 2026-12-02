# SPDX-License-Identifier: GPL-3.0-or-later
# cspell:words dotenv asname withitem posonlyargs kwonlyargs vararg kwarg
"""Bounded security signals from repository samples and separately screened skills."""

from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from backend import skill_safety

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

POLICY_VERSION = "1"
MAX_FINDINGS = 24
MAX_PATH_CHARS = 512
PROMPT_FILES = frozenset({"agents.md", "claude.md", "gemini.md", "skill.md", ".cursorrules", "copilot-instructions.md"})
_HTTP_CLIENTS = frozenset({"requests", "httpx", "urllib.request"})
_HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "request", "urlopen", "send"})
_PAYLOAD_FIELDS = frozenset({"data", "json", "files", "params", "content", "url"})
_CREDENTIAL_PATHS = (".env", ".ssh/", ".aws/", "credentials.json", "id_ed25519", "id_rsa")
_BROWSER_TRANSFER = re.compile(
    r"\b(?:fetch|(?:navigator\.)?sendBeacon|axios\.(?:post|put|patch))\s*\("
    r"[^;\n]{0,800}\b(?:document\.cookie|process\.env\b|(?:local|session)Storage\.getItem\s*\()"
)
_JS_SUFFIXES = frozenset({".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue"})


def is_instruction_path(path: PurePosixPath) -> bool:
    name = path.name.casefold()
    return (
        name in PROMPT_FILES
        or name.endswith((".instructions.md", ".prompt.md"))
        or (path.suffix.casefold() == ".mdc" and ".cursor" in path.parts)
    )


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_name(node.value)}.{node.attr}".lstrip(".")
    return ""


def _is_sensitive(node: ast.AST, aliases: Mapping[str, str]) -> bool:
    expression = node.func if isinstance(node, ast.Call) else node
    name = _resolved(_name(expression), aliases)
    if name in {"os.environ", "os.getenv", "dotenv.dotenv_values", "keyring.get_password"}:
        return True
    if not isinstance(node, ast.Call):
        return False
    path_arguments = node.args if name in {"open", "io.open", "os.open"} else []
    if isinstance(node.func, ast.Attribute) and node.func.attr in {"open", "read_text", "read_bytes"}:
        receiver = node.func.value
        if isinstance(receiver, ast.Call) and _resolved(_name(receiver.func), aliases) in {"Path", "pathlib.Path"}:
            path_arguments = receiver.args
    return any(
        isinstance(arg, ast.Constant)
        and isinstance(arg.value, str)
        and any(marker in arg.value.casefold().replace("\\", "/") for marker in _CREDENTIAL_PATHS)
        for arg in path_arguments
    )


def _resolved(name: str, aliases: Mapping[str, str]) -> str:
    root, dot, rest = name.partition(".")
    return f"{aliases.get(root, root)}{dot}{rest}"


class _PythonFlows(ast.NodeVisitor):
    """Track local assignments from sensitive reads to outbound HTTP payloads."""

    def __init__(self) -> None:
        self.aliases: dict[str, str] = {}
        self.sensitive: set[str] = set()
        self.lines: set[int] = set()

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.asname:
                self.aliases[alias.asname] = alias.name

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module and node.level == 0:
            for alias in node.names:
                self.aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"

    def _tainted(self, node: ast.AST) -> bool:
        return any(
            (isinstance(child, ast.Name) and child.id in self.sensitive) or _is_sensitive(child, self.aliases)
            for child in ast.walk(node)
        )

    def _assign(self, targets: Sequence[ast.expr], value: ast.expr | None) -> None:
        if value is None:
            return
        self.visit(value)
        tainted = self._tainted(value)
        for target in targets:
            for item in ast.walk(target):
                if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store):
                    if tainted:
                        self.sensitive.add(item.id)
                    else:
                        self.sensitive.discard(item.id)

    def visit_Assign(self, node: ast.Assign) -> None:
        self._assign(node.targets, node.value)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._assign([node.target], node.value)

    def visit_withitem(self, node: ast.withitem) -> None:
        targets = [node.optional_vars] if node.optional_vars is not None else []
        self._assign(targets, node.context_expr)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        local = _PythonFlows()
        local.aliases = self.aliases.copy()
        args = node.args
        arguments = {
            arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg) if arg
        }
        local.sensitive = self.sensitive - arguments
        for statement in node.body:
            local.visit(statement)
        self.lines.update(local.lines)

    visit_AsyncFunctionDef = visit_FunctionDef  # noqa: N815 - ast visitor interface

    def visit_Call(self, node: ast.Call) -> None:
        client, _, method = _resolved(_name(node.func), self.aliases).rpartition(".")
        if client in _HTTP_CLIENTS and method in _HTTP_METHODS:
            payloads = [*node.args, *(arg.value for arg in node.keywords if arg.arg in _PAYLOAD_FIELDS)]
            if any(self._tainted(payload) for payload in payloads):
                self.lines.add(node.lineno)
        self.generic_visit(node)


def _python_lines(content: str) -> list[int] | None:
    try:
        analyzer = _PythonFlows()
        analyzer.visit(ast.parse(content))
    except (SyntaxError, ValueError, RecursionError):
        return None
    return sorted(analyzer.lines)


def _location(path: str) -> str:
    return "".join(char for char in path[:MAX_PATH_CHARS] if char.isprintable())


def _skill_findings(catalog: Mapping[str, Any]) -> tuple[list[dict[str, Any]], int]:
    findings: list[dict[str, Any]] = []
    incomplete = 0
    for artifact in catalog["artifacts"]:
        review = artifact["evolved"]["safety_review"]
        incomplete += any(not skill_safety.is_risk_rule(signal["rule"]) for signal in review["findings"])
        root = artifact["skill"]["root"]
        for signal in review["findings"]:
            rule = signal["rule"]
            if not skill_safety.is_risk_rule(rule):
                continue
            path = _location(f"{root}/{signal['path']}")
            findings.append({"rule": rule, "path": path, "line": signal.get("line"), "source": "skill"})
    return findings, incomplete


def analyze(
    files: Sequence[Mapping[str, str]],
    catalog: Mapping[str, Any],
    *,
    revision: str,
    unobserved_skills: int = 0,
    inventory_verified: bool = False,
) -> dict[str, Any]:
    """Publish locations and stable rule IDs without source excerpts or values."""
    findings, incomplete = _skill_findings(catalog)
    screened_entrypoints = {f"{artifact['skill']['root']}/SKILL.md" for artifact in catalog["artifacts"]}
    unparsed = 0
    for file in files:
        path, content = file["path"], file["content"]
        relative = PurePosixPath(path)
        suffix = relative.suffix.casefold()
        lines: list[int] | None = []
        if suffix == ".py":
            lines = _python_lines(content)
        elif suffix in _JS_SUFFIXES:
            lines = [
                number for number, line in enumerate(content.splitlines(), start=1) if _BROWSER_TRANSFER.search(line)
            ]
        if lines is None:
            unparsed += 1
        else:
            findings.extend(
                {"rule": "sensitive_value_to_http_payload", "path": _location(path), "line": line, "source": "code"}
                for line in lines
            )
        if is_instruction_path(relative) and path not in screened_entrypoints:
            findings.extend(
                {"rule": signal["rule"], "path": _location(path), "line": signal.get("line"), "source": "instructions"}
                for signal in skill_safety.instruction_findings(path, content)
            )
    findings.sort(key=lambda hit: (hit["source"] != "code", hit["path"], hit["line"] or 0, hit["rule"]))
    failed = len(catalog["refresh"].get("failed_artifacts", []))
    return {
        "policy": POLICY_VERSION,
        "skillPolicy": skill_safety.POLICY_VERSION,
        "revision": revision,
        "status": "signals_found" if findings else "no_signals_in_sample",
        "findingCount": len(findings),
        "findings": findings[:MAX_FINDINGS],
        "coverage": {
            "sourceFilesSampled": len(files),
            "pythonFilesUnparsed": unparsed,
            "skillsScreened": len(catalog["artifacts"]),
            "skillsIncomplete": incomplete + failed + unobserved_skills,
            "skillInventoryVerified": inventory_verified,
        },
    }


def is_current(report: Any) -> bool:  # noqa: ANN401 - persisted JSON boundary
    return (
        isinstance(report, dict)
        and report.get("policy") == POLICY_VERSION
        and report.get("skillPolicy") == skill_safety.POLICY_VERSION
    )


def summary(report: dict[str, Any] | None) -> dict[str, Any] | None:
    if report is None:
        return None
    return {key: value for key, value in report.items() if key != "findings"}
