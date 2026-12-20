"""Provider-independent text path for GitHub file reads. Keep the MCP blocks intact."""

import re

FILE_TOOL = "github::get_file_contents"
FILE_PATH = ["structuredContent", "fileText"]
FILE_SCHEMA = {
    "type": "object",
    "properties": {
        "fileText": {
            "type": "string",
            "description": "Exact file text, including whitespace. Absent for binary, link-only or ambiguous results.",
        }
    },
}

# A download receipt is metadata. Never let it stand in for missing file bytes.
_RECEIPT = re.compile(
    r"^\s*(?:successfully downloaded\b|file .* is too large to display\b|(?:sha:\s*)?[0-9a-f]{40,64}\s*$)",
    re.I,
)


def _structured_text(value):
    if not isinstance(value, dict) or value.get("encoding") not in (
        None,
        "utf-8",
        "utf8",
        "text",
    ):
        return None
    if (
        value.get("type") in ("dir", "directory", "symlink", "submodule")
        or "blob" in value
    ):
        return None
    for key in ("fileText", "text", "content", "result"):
        text = value.get(key)
        if isinstance(text, str) and not _RECEIPT.match(text):
            return text
    return None


def _extract(blocks, structured):
    resources = [b for b in blocks if b.get("type") == "resource"]
    if any(b.get("type") not in ("text", "resource") for b in blocks):
        return None
    if resources:
        if len(resources) != 1:
            return None
        resource = resources[0].get("resource", {})
        text = resource.get("text")
        return text if isinstance(text, str) and "blob" not in resource else None
    explicit = _structured_text(structured)
    if explicit is not None:
        return explicit
    if len(blocks) != 1:
        return None
    plain = blocks[0].get("text")
    if not isinstance(plain, str) or _RECEIPT.match(plain):
        return None
    return plain if not structured else None


def normalize_file(data: dict) -> None:
    blocks = data.get("content", [])
    original = data.get("structuredContent")
    text = _extract(blocks, original)
    fields = dict(original or {})
    # Reserve this path for validated text only, even when the remote provides it.
    fields.pop("fileText", None)
    if text is not None:
        fields["fileText"] = text
    data["structuredContent"] = fields
