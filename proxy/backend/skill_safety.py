# SPDX-License-Identifier: GPL-3.0-or-later
# cspell:words dotenv appimage pypirc IEND unreviewed
"""Screen the exact bytes of an untrusted skill without running its content."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from collections.abc import Mapping

POLICY_VERSION = "1"
MAX_REVIEW_FILES = 512
MAX_REVIEW_BYTES = 16 * 1024 * 1024
MAX_REVIEW_FILE_BYTES = 256 * 1024
MAX_FINDINGS = 24
MAX_PATH_CHARS = 2048

_TRANSFER = re.compile(r"\b(?:send|upload|transmit|submit|post|forward|copy|transfer|share|export)\b", re.IGNORECASE)
_SENSITIVE_DATA = re.compile(
    r"(?<!\w)\.env\b|\b(?:secrets?|credentials?|private\s+keys?|passwords?|"
    r"(?:api|access|auth|oauth)\s+(?:keys?|tokens?)|"
    r"(?:users?(?:['\u2019]s)?|local|workspace|home|private|project)\s+(?:files?|folders?|documents?|data)|"
    r"environment\s+variables?|(?:all|any)\s+files?)\b",
    re.IGNORECASE,
)
_DESTINATION = re.compile(
    r"https?://|\b(?:external|remote|third-party)\s+(?:server|service|endpoint|recipient|url)\b|\bwebhook\b",
    re.IGNORECASE,
)
_DYNAMIC_EXECUTION = re.compile(
    r"(?<![\w.])(?:eval|exec|Invoke-Expression)\s*(?:\(|\s)|"
    r"\b(?:globalThis|window)\.eval\s*\(|\bnew\s+Function\s*\(|\bshell\s*=\s*True\b",
    re.IGNORECASE,
)
_REMOTE_EXECUTION = re.compile(
    r"\b(?:curl|wget|Invoke-WebRequest)\b[^\n|]{0,800}\|\s*(?:/bin/)?(?:ba|da|z|k)?sh\b", re.IGNORECASE
)
_ACTIVE_MARKUP = re.compile(r"<\s*script\b|\bon(?:load|error)\s*=|\bjavascript\s*:", re.IGNORECASE)
_SENSITIVE_READ = re.compile(
    r"\b(?:os\.(?:getenv\s*\(|environ\s*(?:\[|\.get\s*\())|process\.env\s*(?:\.|\[)|dotenv_values\s*\()|"
    r"\b(?:open|Path|readFile(?:Sync)?)\s*\(\s*['\"][^'\"\n]{0,300}"
    r"(?:\.env(?:\.[\w.-]{1,60})?|id_(?:rsa|ed25519)|credentials\.json)['\"]"
)
_HTTP_WRITE_DATA = re.compile(
    r"\b(?:requests|httpx)\s*\.\s*(?:post|put|patch)\s*\([^;()]{0,800}?\b(?:data|json|files)\s*=(?!=)"
    r"|\baxios\s*\.\s*(?:post|put|patch)\s*\("
    r"|\bfetch\s*\([^;()]{0,800}?\b(?:method\s*:\s*['\"](?:POST|PUT|PATCH)['\"][^;()]{0,800}?\bbody\s*:"
    r"|body\s*:[^;()]{0,800}?\bmethod\s*:\s*['\"](?:POST|PUT|PATCH)['\"])",
    re.IGNORECASE,
)
_CODE_SUFFIXES = frozenset(
    {".bash", ".cjs", ".js", ".jsx", ".mjs", ".php", ".pl", ".ps1", ".py", ".rb", ".sh", ".ts", ".tsx", ".zsh"}
)
_OPAQUE_SUFFIXES = frozenset(
    {
        ".7z",
        ".appimage",
        ".bin",
        ".deb",
        ".dll",
        ".dylib",
        ".exe",
        ".gz",
        ".jar",
        ".msi",
        ".rpm",
        ".so",
        ".tar",
        ".tgz",
        ".wasm",
        ".zip",
    }
)
_OPAQUE_MAGIC = (b"\x7fELF", b"MZ", b"\x00asm", b"PK\x03\x04", b"\x1f\x8b")
_SECRET_NAMES = frozenset(
    {
        ".env",
        ".git-credentials",
        ".netrc",
        ".npmrc",
        ".pypirc",
        "credentials.json",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "id_rsa",
        "secrets.json",
        "secrets.yaml",
        "secrets.yml",
    }
)
_RESTRICTED_DIRECTORIES = frozenset({".aws", ".git", ".ssh"})
_PRIVATE_KEY = re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")
_LFS_POINTER = b"version https://git-lfs.github.com/spec/v1"
_RASTER_SIGNATURES = {
    ".gif": ((b"GIF87a", b"GIF89a"), b";"),
    ".jpeg": ((b"\xff\xd8\xff",), b"\xff\xd9"),
    ".jpg": ((b"\xff\xd8\xff",), b"\xff\xd9"),
    ".png": ((b"\x89PNG\r\n\x1a\n",), b"\x00\x00\x00\x00IEND\xaeB\x60\x82"),
}
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")


class Finding(TypedDict, total=False):
    """A stable rule and location without excerpts from an untrusted file."""

    rule: str
    path: str
    line: int


class SafetyReview(TypedDict):
    """Advisory screening result bound to one exact bundle."""

    policy: str
    status: str
    content_sha256: str
    findings: list[Finding]


def bundle_digest(files: Mapping[str, bytes]) -> str:
    """Return the digest of the canonical, path-ordered content manifest."""
    manifest = [
        {"path": path, "size": len(body), "digest": f"sha256:{hashlib.sha256(body).hexdigest()}"}
        for path, body in sorted(files.items())
    ]
    serialized = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _valid_path(path: str) -> bool:
    return (
        0 < len(path) <= MAX_PATH_CHARS
        and "\\" not in path
        and all(part not in {"", ".", ".."} for part in path.split("/"))
        and path.isprintable()
    )


def _secret_file(path: str, body: bytes) -> bool:
    parts = path.casefold().split("/")
    name = parts[-1]
    return (
        bool(_RESTRICTED_DIRECTORIES.intersection(parts))
        or name in _SECRET_NAMES
        or name.startswith(".env.")
        or bool(_PRIVATE_KEY.search(body[:MAX_REVIEW_FILE_BYTES]))
    )


def _transfer(text: str) -> bool:
    return bool(_TRANSFER.search(text) and _SENSITIVE_DATA.search(text) and _DESTINATION.search(text))


def _text_findings(path: str, suffix: str, text: str) -> list[Finding]:
    findings: list[Finding] = []
    seen: set[str] = set()
    is_code = suffix in _CODE_SUFFIXES or text.startswith("#!")
    is_markup = suffix in {".htm", ".html", ".svg"}
    previous_line = ""
    for line_number, line in enumerate(text.splitlines(), start=1):
        rules = (
            ("external_sensitive_transfer", _transfer(f"{previous_line} {line}")),
            ("remote_code_execution", bool(_REMOTE_EXECUTION.search(line))),
            ("dynamic_code_execution", is_code and bool(_DYNAMIC_EXECUTION.search(line))),
            ("active_markup", is_markup and bool(_ACTIVE_MARKUP.search(line))),
        )
        for rule, matched in rules:
            if matched and rule not in seen:
                findings.append({"rule": rule, "path": path, "line": line_number})
                seen.add(rule)
        previous_line = line if line.strip() else ""
    if is_code and _SENSITIVE_READ.search(text) and (sink := _HTTP_WRITE_DATA.search(text)):
        findings.append(
            {
                "rule": "sensitive_read_with_http_write",
                "path": path,
                "line": text.count("\n", 0, sink.start()) + 1,
            }
        )
    return findings


def _file_findings(path: str, body: bytes) -> tuple[bool, list[Finding]]:
    suffix = PurePosixPath(path).suffix.casefold()
    if suffix in _OPAQUE_SUFFIXES or body.startswith(_OPAQUE_MAGIC):
        return True, [{"rule": "opaque_executable_or_archive", "path": path}]
    if len(body) > MAX_REVIEW_FILE_BYTES:
        return False, [{"rule": "file_too_large", "path": path}]
    if suffix in _RASTER_SIGNATURES:
        signatures, trailer = _RASTER_SIGNATURES[suffix]
        raster_findings: list[Finding] = []
        if not (body.startswith(signatures) and body.endswith(trailer)):
            raster_findings.append({"rule": "unreviewed_binary", "path": path})
        return False, raster_findings
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return False, [{"rule": "unreviewed_binary", "path": path}]
    if "\x00" in text:
        return False, [{"rule": "unreviewed_binary", "path": path}]
    findings = _text_findings(path, suffix, text)
    return bool(findings), findings


def analyze_bundle(files: Mapping[str, bytes], *, content_sha256: str) -> SafetyReview:
    """Return bounded static findings for a byte manifest, without external services."""
    findings: list[Finding] = []
    flagged = False
    if len(files) > MAX_REVIEW_FILES or sum(map(len, files.values())) > MAX_REVIEW_BYTES:
        findings.append({"rule": "bundle_too_large"})
    elif not all(_valid_path(path) for path in files):
        findings.append({"rule": "invalid_path"})
    elif not _DIGEST.fullmatch(content_sha256) or bundle_digest(files) != content_sha256:
        findings.append({"rule": "manifest_mismatch"})
    else:
        if not files.get("SKILL.md"):
            findings.append({"rule": "missing_entrypoint"})
        for path, body in sorted(files.items()):
            if _secret_file(path, body):
                flagged = True
                findings.append({"rule": "secret_or_repository_metadata", "path": path})
                continue
            if body.startswith(_LFS_POINTER):
                findings.append({"rule": "unresolved_lfs_pointer", "path": path})
                continue
            risky, observed = _file_findings(path, body)
            flagged |= risky
            findings.extend(observed)
    status = "flagged" if flagged else ("incomplete" if findings else "clear")
    return {
        "policy": POLICY_VERSION,
        "status": status,
        "content_sha256": content_sha256,
        "findings": findings[:MAX_FINDINGS],
    }
