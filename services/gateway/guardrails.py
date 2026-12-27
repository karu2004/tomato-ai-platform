import json
import re
from typing import Any
import jsonschema


# English + Indian PII patterns + Hindi/Devanagari digit & keyword patterns
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
AADHAAR_RE = re.compile(r"\b[2-9][0-9]{3}[\s-]?[0-9]{4}[\s-]?[0-9]{4}\b")
AADHAAR_HI_RE = re.compile(r"[२-९][०-९]{3}[\s-]?[०-९]{4}[\s-]?[०-९]{4}")
PHONE_RE = re.compile(r"(?:\+91[\s-]?)?[6-9]\d{9}\b|\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b")
PHONE_HI_RE = re.compile(r"(?:\+९१[\s-]?)?[६-९][०-९]{9}")

DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def redact_pii(text: str) -> tuple[str, bool]:
    """Redact phone, email, Aadhaar, PAN (including Hindi/Devanagari digits). Returns (redacted_text, changed)."""
    if not text:
        return text, False

    original = text
    text = EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    text = PAN_RE.sub("[REDACTED_PAN]", text)
    text = AADHAAR_RE.sub("[REDACTED_AADHAAR]", text)
    text = AADHAAR_HI_RE.sub("[REDACTED_AADHAAR]", text)
    text = PHONE_RE.sub("[REDACTED_PHONE]", text)
    text = PHONE_HI_RE.sub("[REDACTED_PHONE]", text)
    return text, (text != original)


def redact_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    redacted_any = False
    out = []
    for msg in messages:
        new_msg = dict(msg)
        content = msg.get("content")
        if isinstance(content, str):
            clean, changed = redact_pii(content)
            if changed:
                redacted_any = True
            new_msg["content"] = clean
        elif isinstance(content, list):
            new_parts = []
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    clean, changed = redact_pii(part["text"])
                    if changed:
                        redacted_any = True
                    new_part = dict(part)
                    new_part["text"] = clean
                    new_parts.append(new_part)
                else:
                    new_parts.append(part)
            new_msg["content"] = new_parts
        out.append(new_msg)
    return out, redacted_any


def check_blocked_topics(messages: list[dict[str, Any]], blocked_topics: list[str]) -> str | None:
    """Return the matched blocked topic if any message violates the policy, else None."""
    if not blocked_topics:
        return None
    combined = " ".join(
        m.get("content", "") for m in messages if isinstance(m.get("content"), str)
    ).lower()
    normalized_combined = re.sub(r"[_-]+", " ", combined)
    for topic in blocked_topics:
        t_clean = re.sub(r"[_-]+", " ", topic.strip().lower())
        if t_clean and (t_clean in normalized_combined or topic.lower() in combined):
            return topic
    return None


def validate_json_output(content: str, response_format: dict[str, Any] | None) -> tuple[bool, str | None]:
    """Validate response content against response_format (json_object or json_schema)."""
    if not response_format:
        return True, None
    fmt_type = response_format.get("type")
    if fmt_type not in ("json_object", "json_schema"):
        return True, None

    try:
        parsed = json.loads(content)
    except Exception as exc:
        return False, f"Invalid JSON: {exc}"

    if fmt_type == "json_schema":
        schema_obj = response_format.get("json_schema", {})
        schema = schema_obj.get("schema", schema_obj) if isinstance(schema_obj, dict) else {}
        if schema:
            try:
                jsonschema.validate(instance=parsed, schema=schema)
            except jsonschema.ValidationError as exc:
                return False, f"JSON schema validation error: {exc.message}"
    return True, None
