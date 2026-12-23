"""
Completion Validation Service
=============================
Deterministic, type-safe validation for Document Completion Engine field
answers and session completeness recalculation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import math
import re
from typing import Any, Optional


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_ALLOWED_RE = re.compile(r"^[+]?[0-9\s().-]{7,25}$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MAX_REGEX_PATTERN_LENGTH = 512
MAX_REGEX_INPUT_LENGTH = 2000


def is_safe_regex_pattern(pattern: str) -> tuple[bool, Optional[str]]:
    """
    Validate that a regex pattern is well-formed, within length limits,
    and free of nested quantifiers / quantified alternations that can
    trigger catastrophic backtracking (ReDoS).
    """
    if not isinstance(pattern, str) or not pattern:
        return False, "Validation pattern must be a non-empty string"
    if len(pattern) > MAX_REGEX_PATTERN_LENGTH:
        return False, f"Validation pattern exceeds {MAX_REGEX_PATTERN_LENGTH} characters"

    # Scan for nested quantifiers: ( ... (+|*|{...}) ... ) (+|*|?|{...})
    # and quantified alternations: ( ... | ... ) (+|*|{...})
    group_stack: list[dict[str, bool]] = []
    in_char_class = False
    i = 0
    n = len(pattern)

    while i < n:
        ch = pattern[i]
        if ch == "\\":
            i += 2
            continue
        if in_char_class:
            if ch == "]":
                in_char_class = False
            i += 1
            continue
        if ch == "[":
            in_char_class = True
            i += 1
            continue
        if ch == "(":
            group_stack.append({"has_quantifier": False, "has_alternation": False})
            i += 1
            continue
        if ch == "|":
            if group_stack:
                group_stack[-1]["has_alternation"] = True
            i += 1
            continue
        if ch == ")":
            group_info = group_stack.pop() if group_stack else {"has_quantifier": False, "has_alternation": False}
            # Check if followed by a quantifier
            next_ch = pattern[i + 1] if i + 1 < n else ""
            is_quantified = next_ch in ("+", "*", "?", "{")
            if is_quantified and (group_info["has_quantifier"] or group_info["has_alternation"]):
                return False, "Validation pattern contains unsafe nested quantifiers"
            if is_quantified and group_stack:
                group_stack[-1]["has_quantifier"] = True
            elif group_info["has_quantifier"] and group_stack:
                group_stack[-1]["has_quantifier"] = True
            i += 1
            continue
        if ch in ("+", "*", "{"):
            if group_stack:
                group_stack[-1]["has_quantifier"] = True
        i += 1

    try:
        re.compile(pattern)
    except re.error:
        return False, "Validation pattern is not a valid regular expression"

    return True, None


@dataclass(frozen=True)
class FieldValidationResult:
    status: str  # "MISSING" | "VALID" | "INVALID"
    normalized_value: Any
    error: Optional[str] = None


def is_empty_value(raw_value: Any) -> bool:
    """Determine if an answer is empty. Note: False and 0 are NOT empty."""
    if raw_value is None:
        return True
    if isinstance(raw_value, str) and raw_value.strip() == "":
        return True
    if isinstance(raw_value, (list, dict)) and len(raw_value) == 0:
        return True
    return False


def _validate_string_rules(text: str, rules: dict[str, Any], label: str) -> Optional[str]:
    min_len = rules.get("minLength")
    max_len = rules.get("maxLength")
    pattern = rules.get("pattern")

    if min_len is not None and len(text) < min_len:
        return f"{label} must be at least {min_len} characters"
    if max_len is not None and len(text) > max_len:
        return f"{label} must be at most {max_len} characters"
    if pattern is not None:
        if len(text) > MAX_REGEX_INPUT_LENGTH:
            return f"{label} exceeds maximum length ({MAX_REGEX_INPUT_LENGTH}) for pattern validation"
        safe, reason = is_safe_regex_pattern(pattern)
        if not safe:
            return f"{label} cannot be validated: {reason}"
        try:
            if not re.fullmatch(pattern, text):
                return f"{label} does not match the required pattern"
        except re.error:
            return f"{label} cannot be validated: invalid regular expression"
    return None


def validate_field_value(field: Any, raw_value: Any) -> FieldValidationResult:
    """
    Deterministically validate a single field answer against its TemplateField
    type, required flag, and validationRules.
    """
    field_type = getattr(field.fieldType, "value", field.fieldType)
    label = getattr(field, "label", None) or getattr(field, "key", "Field")
    required = bool(getattr(field, "required", True))
    rules: dict[str, Any] = getattr(field, "validationRules", None) or {}

    if is_empty_value(raw_value):
        if required:
            return FieldValidationResult(
                status="MISSING",
                normalized_value=None,
                error=f"{label} is required",
            )
        return FieldValidationResult(
            status="VALID",
            normalized_value=None,
            error=None,
        )

    if field_type == "TEXT":
        if isinstance(raw_value, bool) or not isinstance(raw_value, str):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be a text string",
            )
        cleaned = raw_value.strip()
        err = _validate_string_rules(cleaned, rules, label)
        if err:
            return FieldValidationResult(status="INVALID", normalized_value=None, error=err)
        return FieldValidationResult(status="VALID", normalized_value=cleaned)

    if field_type == "NUMBER":
        if isinstance(raw_value, bool):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be a number",
            )
        if isinstance(raw_value, (int, float)):
            num = float(raw_value)
            normalized: int | float = raw_value
        elif isinstance(raw_value, str):
            stripped = raw_value.strip()
            try:
                if re.fullmatch(r"[+-]?\d+", stripped):
                    normalized = int(stripped)
                    num = float(normalized)
                else:
                    num = float(stripped)
                    normalized = num
            except ValueError:
                return FieldValidationResult(
                    status="INVALID",
                    normalized_value=None,
                    error=f"{label} must be a valid number",
                )
        else:
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be a valid number",
            )

        if math.isnan(num) or math.isinf(num):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be a finite number",
            )

        min_val = rules.get("minValue")
        max_val = rules.get("maxValue")
        if min_val is not None and num < float(min_val):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be at least {min_val}",
            )
        if max_val is not None and num > float(max_val):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be at most {max_val}",
            )
        return FieldValidationResult(status="VALID", normalized_value=normalized)

    if field_type == "DATE":
        if not isinstance(raw_value, str) or not _ISO_DATE_RE.fullmatch(raw_value.strip()):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be an ISO-8601 date in YYYY-MM-DD format",
            )
        cleaned = raw_value.strip()
        try:
            parsed_date = date.fromisoformat(cleaned)
        except ValueError:
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} is not a valid calendar date",
            )
        return FieldValidationResult(
            status="VALID",
            normalized_value=parsed_date.isoformat(),
        )

    if field_type == "BOOLEAN":
        if isinstance(raw_value, bool):
            return FieldValidationResult(status="VALID", normalized_value=raw_value)
        if isinstance(raw_value, str):
            lowered = raw_value.strip().lower()
            if lowered == "true":
                return FieldValidationResult(status="VALID", normalized_value=True)
            if lowered == "false":
                return FieldValidationResult(status="VALID", normalized_value=False)
        return FieldValidationResult(
            status="INVALID",
            normalized_value=None,
            error=f"{label} must be a boolean (true or false)",
        )

    if field_type == "SELECT":
        if not isinstance(raw_value, str):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be one of the configured options",
            )
        options = rules.get("options") or []
        cleaned = raw_value.strip()
        if cleaned not in options:
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be one of: {', '.join(options)}",
            )
        return FieldValidationResult(status="VALID", normalized_value=cleaned)

    if field_type == "EMAIL":
        if not isinstance(raw_value, str):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be a valid email address",
            )
        cleaned = raw_value.strip()
        if not _EMAIL_RE.fullmatch(cleaned):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be a valid email address",
            )
        err = _validate_string_rules(cleaned, rules, label)
        if err:
            return FieldValidationResult(status="INVALID", normalized_value=None, error=err)
        return FieldValidationResult(status="VALID", normalized_value=cleaned)

    if field_type == "PHONE":
        if not isinstance(raw_value, str):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be a valid phone number",
            )
        cleaned = raw_value.strip()
        digits = re.sub(r"\D", "", cleaned)
        if not _PHONE_ALLOWED_RE.fullmatch(cleaned) or not (7 <= len(digits) <= 15):
            return FieldValidationResult(
                status="INVALID",
                normalized_value=None,
                error=f"{label} must be a valid phone number (7-15 digits)",
            )
        err = _validate_string_rules(cleaned, rules, label)
        if err:
            return FieldValidationResult(status="INVALID", normalized_value=None, error=err)
        return FieldValidationResult(status="VALID", normalized_value=cleaned)

    return FieldValidationResult(
        status="INVALID",
        normalized_value=None,
        error=f"Unsupported field type: {field_type}",
    )


def evaluate_session_completeness(
    fields: list[Any],
    value_records: list[Any],
) -> dict[str, Any]:
    """
    Recalculate missing required fields, validation errors, and overall
    completion status from persisted DocumentCompletionValue rows.
    """
    by_field_id = {v.templateFieldId: v for v in value_records}
    missing_required: list[str] = []
    validation_errors: list[dict[str, str]] = []

    for field in fields:
        rec = by_field_id.get(field.id)
        status = getattr(rec.status, "value", rec.status) if rec else "MISSING"
        err = rec.validationError if rec else None

        if status == "MISSING" and field.required:
            missing_required.append(field.key)
        elif status == "INVALID":
            validation_errors.append(
                {
                    "fieldKey": field.key,
                    "error": err or f"{field.label} is invalid",
                }
            )

    is_complete = len(missing_required) == 0 and len(validation_errors) == 0
    return {
        "missingRequiredFields": missing_required,
        "validationErrors": validation_errors,
        "isComplete": is_complete,
        "recommendedStatus": "READY" if is_complete else "IN_PROGRESS",
    }
