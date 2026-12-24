"""Offline API contract tools for provider development (V3 API-002, API-004, API-010, API-011).

These tools work on sanitized captures and recorded responses only. They make no network calls and
never execute generated code. They do not depend on Reverse API Engineer: an engineer may capture a
HAR file with any tool, and this module inspects it.

* ``sanitize_har``: removes credentials, cookies and secret-looking query values, and keeps response
  bodies as a shape only (types and keys), never as values. Captures can contain private data.
* ``endpoint_inventory``: distinct (method, path) pairs with counts and status codes.
* ``json_shape`` and ``shape_fingerprint``: a value-free description of a JSON response and its hash.
* ``validate_response``: a small validator for the JSON-Schema subset provider responses use. It
  raises on a mismatch instead of guessing.
* ``contract_changes``: compares two shapes and reports added, removed and retyped paths (API-010).
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qsl, urlsplit, urlunsplit, urlencode

from core import provider_runtime as pr

SENSITIVE_HEADER = re.compile(r"(authori[sz]ation|cookie|token|secret|api[-_]?key|session|passw|x-amz-security)", re.I)
SENSITIVE_PARAM = re.compile(r"(token|secret|key|session|sig|signature|passw|auth|code)", re.I)
REDACTED = "[REDACTED]"
_JSON_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


class ContractError(ValueError):
    """Raised when a response does not match the declared contract."""


def _is_sensitive_name(name: str) -> bool:
    return bool(SENSITIVE_HEADER.search(name))


def sanitize_url(url: str) -> str:
    """Strip userinfo and redact sensitive query values. Path and host are kept."""
    parts = urlsplit(url)
    netloc = parts.hostname or ""
    if parts.port:
        netloc = f"{netloc}:{parts.port}"
    query = [(k, REDACTED if SENSITIVE_PARAM.search(k) else v) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
    return urlunsplit((parts.scheme, netloc, parts.path, urlencode(query), ""))


def _sanitize_headers(headers: Iterable[Mapping[str, Any]]) -> list[dict]:
    out = []
    for header in headers or []:
        name = str(header.get("name", ""))
        value = REDACTED if _is_sensitive_name(name) else str(header.get("value", ""))
        out.append({"name": name, "value": value})
    return out


def _body_shape(text: str | None, mime: str | None) -> Any:
    if not text or "json" not in str(mime or "").lower():
        return None
    try:
        return json_shape(json.loads(text))
    except ValueError:
        return {"type": "unparseable_json"}


def sanitize_har(har: Mapping[str, Any]) -> dict:
    """Return a capture that is safe to store and to hand to a reviewer or an engineering tool."""
    log = har.get("log") if isinstance(har, Mapping) else None
    if not isinstance(log, Mapping) or not isinstance(log.get("entries"), list):
        raise ContractError("not a HAR capture: expected log.entries")
    entries = []
    for entry in log["entries"]:
        request = entry.get("request", {})
        response = entry.get("response", {})
        content = response.get("content", {}) or {}
        post = request.get("postData", {}) or {}
        entries.append({
            "method": str(request.get("method", "GET")).upper(),
            "url": sanitize_url(str(request.get("url", ""))),
            "status": response.get("status"),
            "request_headers": _sanitize_headers(request.get("headers")),
            "request_mime": post.get("mimeType"),
            "request_body_shape": _body_shape(post.get("text"), post.get("mimeType")),
            "response_mime": content.get("mimeType"),
            "response_body_shape": _body_shape(content.get("text"), content.get("mimeType")),
        })
    return {"source": "sanitized_har", "entries": entries, "cookies": "dropped", "bodies": "shape_only"}


def endpoint_inventory(sanitized: Mapping[str, Any]) -> list[dict]:
    """Distinct method and path pairs, most used first. Query strings are excluded."""
    counts: dict[tuple[str, str], dict] = {}
    for entry in sanitized.get("entries", []):
        path = urlsplit(entry["url"]).path or "/"
        key = (entry["method"], path)
        row = counts.setdefault(key, {"method": key[0], "path": key[1], "count": 0, "statuses": set()})
        row["count"] += 1
        if entry.get("status") is not None:
            row["statuses"].add(int(entry["status"]))
    rows = []
    for row in counts.values():
        rows.append({**row, "statuses": sorted(row["statuses"])})
    return sorted(rows, key=lambda r: (-r["count"], r["method"], r["path"]))


def json_shape(value: Any, path: str = "$") -> Any:
    """A value-free description: types for scalars, and key shapes for objects and arrays."""
    if isinstance(value, bool):
        return {"type": "boolean"}
    if value is None:
        return {"type": "null"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if isinstance(value, list):
        return {"type": "array", "items": json_shape(value[0]) if value else None}
    if isinstance(value, dict):
        return {"type": "object", "properties": {str(k): json_shape(v) for k, v in sorted(value.items())}}
    return {"type": "unknown"}


def shape_fingerprint(shape: Any) -> str:
    canonical = json.dumps(shape, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _flatten(shape: Any, path: str = "$") -> dict[str, str]:
    """Map each JSON path to its type. Used to compare two contracts."""
    if not isinstance(shape, dict):
        return {}
    out = {path: str(shape.get("type"))}
    props = shape.get("properties")
    if isinstance(props, dict):
        for key, sub in props.items():
            out.update(_flatten(sub, f"{path}.{key}"))
    if shape.get("items") is not None:
        out.update(_flatten(shape["items"], f"{path}[]"))
    return out


def contract_changes(baseline: Any, current: Any) -> dict[str, list]:
    """Added, removed and retyped paths between a recorded contract and a new response (API-010)."""
    old, new = _flatten(baseline), _flatten(current)
    return {
        "added": sorted(p for p in new if p not in old),
        "removed": sorted(p for p in old if p not in new),
        "retyped": sorted(p for p in old if p in new and old[p] != new[p]),
    }


def validate_response(value: Any, schema: Mapping[str, Any], path: str = "$") -> None:
    """Validate against a JSON-Schema subset: type, required, properties, items, enum.

    Unknown keywords are rejected, so a schema can never silently verify less than it says.
    """
    allowed = {"type", "required", "properties", "items", "enum", "description"}
    unknown = set(schema) - allowed
    if unknown:
        raise ContractError(f"{path}: unsupported schema keyword(s) {sorted(unknown)}")
    declared = schema.get("type")
    if declared is not None:
        names = declared if isinstance(declared, list) else [declared]
        if any(n not in _JSON_TYPES for n in names):
            raise ContractError(f"{path}: unknown type in schema {names}")
        if not any(_matches(value, n) for n in names):
            raise ContractError(f"{path}: expected {'/'.join(names)}, got {_type_name(value)}")
    if "enum" in schema and value not in schema["enum"]:
        raise ContractError(f"{path}: value not in enum")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                raise ContractError(f"{path}: missing required field {key!r}")
        for key, sub in (schema.get("properties") or {}).items():
            if key in value:
                validate_response(value[key], sub, f"{path}.{key}")
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            validate_response(item, schema["items"], f"{path}[{index}]")


def _matches(value: Any, name: str) -> bool:
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "string":
        return isinstance(value, str)
    if name == "array":
        return isinstance(value, list)
    return isinstance(value, dict)


def _type_name(value: Any) -> str:
    for name in ("null", "boolean", "integer", "number", "string", "array", "object"):
        if _matches(value, name):
            return name
    return type(value).__name__


def validate_provider_response(provider_id: str, value: Any, schema: Mapping[str, Any]) -> None:
    """Raise ``InvalidOutput`` so the runtime treats a contract breach as a provider output failure."""
    try:
        validate_response(value, schema)
    except ContractError as exc:
        raise pr.InvalidOutput(f"{provider_id}: response contract violated: {exc}") from exc
