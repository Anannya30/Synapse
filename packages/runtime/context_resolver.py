"""Expand planned arguments from committed, owner-scoped dependency outputs."""

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

from jsonschema import SchemaError, ValidationError

from packages.gateway_core.references import (
    MAX_DEPTH,
    Arguments,
    OutputReference,
    ReferenceErrorCode,
    map_arguments,
    references,
)
from packages.gateway_core.validator import validate_tool_args

MAX_BYTES = 256 * 1024
Loader = Callable[[set[str]], Awaitable[dict[str, Any]]]

# Defense in depth for tool data. The resolver has no credential-store access.
_SECRET_FIELD = re.compile(
    r"(?:password|passwd|token|apiKey|clientSecret|privateKey|authorization|cookie|secret|credentials)$",
    re.I,
)
_SECRET_TEXT = re.compile(
    r"(?i)(?:\bbearer\s+\S+|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:gh[pousr]_|github_pat_)[\w-]{12,}|\beyJ[\w-]+\.[\w-]+\.[\w-]+|(?:password|api[_-]?key|access[_-]?token|client[_-]?secret)\b[\x22']?\s*[:=]\s*\S+)"
)


def sensitive_field(key: str) -> bool:
    return bool(_SECRET_FIELD.search(re.sub(r"[^a-zA-Z0-9]", "", key)))


def check_data(value: Any, depth: int = 0, *, sensitive: bool = True) -> None:
    if depth > MAX_DEPTH:
        raise ReferenceErrorCode("context.depth_limit")
    if isinstance(value, dict):
        for key, item in value.items():
            if sensitive and sensitive_field(key):
                raise ReferenceErrorCode("context.sensitive_output")
            check_data(item, depth + 1, sensitive=sensitive)
    elif isinstance(value, list):
        for item in value:
            check_data(item, depth + 1, sensitive=sensitive)
    elif isinstance(value, str) and sensitive and _SECRET_TEXT.search(value):
        raise ReferenceErrorCode("context.sensitive_output")


def size(value: Any) -> int:
    # Stream the encoding so repeated references cannot build a giant JSON string.
    count = 0
    try:
        for chunk in json.JSONEncoder(
            ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).iterencode(value):
            count += len(chunk.encode())
            if count > MAX_BYTES:
                raise ReferenceErrorCode("context.size_limit")
    except ReferenceErrorCode:
        raise
    except (ValueError, TypeError, RecursionError):
        raise ReferenceErrorCode("context.invalid_json") from None
    return count


def select_value(outputs: dict[str, Any], ref: OutputReference) -> Any:
    if ref.step_id not in outputs:
        raise ReferenceErrorCode("context.unavailable_output")
    value = outputs[ref.step_id]
    for part in ref.path:
        if isinstance(part, str):
            if sensitive_field(part):
                raise ReferenceErrorCode("context.sensitive_output")
            if not isinstance(value, dict):
                raise ReferenceErrorCode("context.path_type")
            if part not in value:
                raise ReferenceErrorCode("context.missing_field")
        else:
            if not isinstance(value, list):
                raise ReferenceErrorCode("context.path_type")
            if part >= len(value):
                raise ReferenceErrorCode("context.invalid_index")
        value = value[part]
    return value


async def resolve_arguments(
    template: Arguments, schema: dict, load: Loader | None = None
) -> Arguments:
    ids = references(template)
    if ids and load is None:
        raise ReferenceErrorCode("context.unavailable_output")
    outputs = await load(ids) if ids and load else {}
    remaining = MAX_BYTES

    def replace(ref: OutputReference) -> Any:
        nonlocal remaining
        value = select_value(outputs, ref)
        check_data(value)
        remaining -= size(value)
        if remaining < 0:
            raise ReferenceErrorCode("context.size_limit")
        return value

    result = map_arguments(template, replace)
    if not isinstance(result, dict):
        raise ReferenceErrorCode("context.argument_type")
    if ids:
        check_data(result, sensitive=False)
        size(result)
    try:
        validate_tool_args(schema, result)
    except (ValidationError, SchemaError):
        raise ReferenceErrorCode("context.input_schema") from None
    return result
