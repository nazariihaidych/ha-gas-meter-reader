"""Reading a meter photo: the AI prompt, parsing its answer and checking the value.

The parsing and validation functions are pure so they can be tested without
Home Assistant. Only `async_read_with_ai_task` talks to Home Assistant.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import TYPE_CHECKING, Any

from .const import (
    STATUS_METER_MISMATCH,
    STATUS_NEEDS_REVIEW,
    STATUS_OCR_FAILED,
    STATUS_OK,
)
from .photo import normalize_meter_id

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


@dataclass(slots=True)
class Attachment:
    """One image sent to the model, with what it shows."""

    media_content_id: str
    description: str


@dataclass(slots=True)
class OcrResult:
    """What was read from a photo."""

    value: float | None = None
    raw_reading: str = ""
    meter_id: str = ""
    readable: bool = False
    notes: str = ""
    errors: list[str] = field(default_factory=list)
    meter_changed: bool = False
    needs_teaching: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Serialize for storage."""
        return {
            "value": self.value,
            "raw_reading": self.raw_reading,
            "meter_id": self.meter_id,
            "readable": self.readable,
            "notes": self.notes,
            "errors": list(self.errors),
            "meter_changed": self.meter_changed,
            "details": self.details,
        }


def build_instructions(
    attachments: list[Attachment],
    integer_digits: int | None,
    decimal_digits: int,
    meter_id_hint: str,
    expected_meter_id: str,
) -> str:
    """Prompt for the AI Task: what each image shows and how to answer."""
    lines = [
        "You read a household gas meter (mechanical drum counter) from photos.",
        "The attached images are, in order:",
    ]
    lines += [f"{i}. {a.description}" for i, a in enumerate(attachments, start=1)]
    lines += [
        "",
        "Reading rules:",
        "- The counter shows cubic metres. Whole cubic metres are usually black or white digits;",
        "  the fraction is usually red digits or digits after a comma or a red frame.",
        "- Put the whole-number digits, including leading zeros, in integer_digits.",
        "- Put the fraction digits in fraction_digits (empty if there are none).",
    ]
    if integer_digits:
        lines.append(f"- This meter has {integer_digits} whole-number digits.")
    lines.append(f"- This meter has {decimal_digits} fraction digits.")
    lines += [
        "- A drum caught between two numbers shows the LOWER number, except that the",
        "  last (rightmost) drum may be rounded to the nearest.",
        "- Copy digits exactly; never invent a digit. If a digit cannot be read, set",
        "  readable to false and explain in notes.",
        "",
        "Meter id rules:",
        "- meter_id is the meter's serial number printed on the meter face or on a sticker",
        "  (often labelled No, №, S/N or Зав. №). Return it exactly as printed, digits and letters only.",
        "- Return an empty meter_id if none is visible.",
    ]
    if meter_id_hint:
        lines.append(f"- Hint on where or how the id is printed: {meter_id_hint}")
    if expected_meter_id:
        lines.append(
            f"- The meter installed last time had id {expected_meter_id}; it may have been replaced,"
            " so report what you actually see."
        )
    return "\n".join(lines)


def parse_ai_answer(
    data: Any, integer_digits: int | None, decimal_digits: int
) -> OcrResult:
    """Turn the AI Task answer into a value, checking digit counts."""
    result = OcrResult()
    if not isinstance(data, dict):
        result.errors.append("The AI answer was not structured data")
        return result

    integer = re.sub(r"\D", "", str(data.get("integer_digits") or ""))
    fraction = re.sub(r"\D", "", str(data.get("fraction_digits") or ""))
    result.meter_id = normalize_meter_id(data.get("meter_id"))
    result.notes = str(data.get("notes") or "")
    readable = data.get("readable")
    result.readable = bool(readable) if readable is not None else bool(integer)
    result.raw_reading = f"{integer}.{fraction}" if fraction else integer

    if not integer:
        result.errors.append("No whole-number digits were read")
        result.readable = False
        return result
    if integer_digits and len(integer) != integer_digits:
        result.errors.append(
            f"Expected {integer_digits} whole-number digits, read {len(integer)}"
        )
    if decimal_digits and fraction and len(fraction) != decimal_digits:
        result.errors.append(
            f"Expected {decimal_digits} fraction digits, read {len(fraction)}"
        )
    result.value = parse_reading(integer, fraction)
    return result


def parse_reading(integer: str, fraction: str = "") -> float:
    """Combine digit strings into a number of cubic metres."""
    value = float(int(integer))
    if fraction:
        value += int(fraction) / 10 ** len(fraction)
    return round(value, 6)


def parse_manual_reading(text: str | float | int) -> float:
    """Parse a reading typed by a person: '12345.678', '12345,678' or a number."""
    if isinstance(text, (int, float)):
        return round(float(text), 6)
    cleaned = str(text).strip().replace(" ", "").replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d+)?", cleaned):
        raise ValueError(f"Not a meter reading: {text!r}")
    return round(float(cleaned), 6)


@dataclass(slots=True)
class Verdict:
    """Whether a reading can be accepted, and why not."""

    status: str
    reasons: list[str]


def judge_reading(
    ocr: OcrResult,
    expected_meter_id: str,
    previous_value: float | None,
    previous_time: datetime | None,
    taken_at: datetime,
    max_daily_consumption: float,
) -> Verdict:
    """Decide the status of a new reading against the last accepted one."""
    reasons = list(ocr.errors)
    if ocr.notes:
        reasons.append(ocr.notes)
    if ocr.value is None:
        return Verdict(STATUS_OCR_FAILED, reasons or ["The reading could not be read"])

    expected = normalize_meter_id(expected_meter_id)
    if ocr.meter_id and expected and ocr.meter_id != expected:
        reasons.append(f"Meter id on photo is {ocr.meter_id}, profile has {expected}")
        return Verdict(STATUS_METER_MISMATCH, reasons)
    if ocr.meter_changed:
        reasons.append(
            f"The serial number area looks different from meter {expected}:"
            " was the meter replaced?"
        )
        return Verdict(STATUS_METER_MISMATCH, reasons)
    if not ocr.readable:
        # A best guess exists: let a person confirm or correct it.
        return Verdict(STATUS_NEEDS_REVIEW, reasons or ["Some digits are unclear"])

    if previous_value is not None:
        if ocr.value < previous_value:
            reasons.append(
                f"Reading {ocr.value} is lower than the previous {previous_value}"
                " (misread, or was the meter replaced?)"
            )
        elif previous_time is not None and max_daily_consumption > 0:
            days = max((taken_at - previous_time).total_seconds() / 86400, 1 / 24)
            per_day = (ocr.value - previous_value) / days
            if per_day > max_daily_consumption:
                reasons.append(
                    f"Consumption of {per_day:.1f} m³/day is above the limit of"
                    f" {max_daily_consumption:g} m³/day"
                )
    if reasons:
        return Verdict(STATUS_NEEDS_REVIEW, reasons)
    return Verdict(STATUS_OK, [])


async def async_read_with_ai_task(
    hass: HomeAssistant,
    entity_id: str,
    attachments: list[Attachment],
    integer_digits: int | None,
    decimal_digits: int,
    meter_id_hint: str,
    expected_meter_id: str,
) -> OcrResult:
    """Ask the configured AI Task entity to read the meter."""
    # Imported here so the pure helpers above load without Home Assistant.
    import voluptuous as vol  # noqa: PLC0415

    from homeassistant.components import ai_task  # noqa: PLC0415
    from homeassistant.helpers import selector  # noqa: PLC0415

    structure = vol.Schema(
        {
            vol.Required(
                "integer_digits",
                description="Whole cubic metre digits, with leading zeros",
            ): selector.TextSelector(),
            vol.Required(
                "fraction_digits",
                description="Fraction digits (red drums), empty if none",
            ): selector.TextSelector(),
            vol.Required(
                "meter_id", description="Meter serial number, empty if not visible"
            ): selector.TextSelector(),
            vol.Required(
                "readable", description="False if any reading digit is unclear"
            ): selector.BooleanSelector(),
            vol.Optional(
                "notes", description="Short note about problems, if any"
            ): selector.TextSelector(),
        }
    )
    answer = await ai_task.async_generate_data(
        hass,
        task_name="gas_meter_reading",
        entity_id=entity_id,
        instructions=build_instructions(
            attachments, integer_digits, decimal_digits, meter_id_hint, expected_meter_id
        ),
        structure=structure,
        attachments=[
            {"media_content_id": a.media_content_id, "media_content_type": "image/jpeg"}
            for a in attachments
        ],
    )
    return parse_ai_answer(answer.data, integer_digits, decimal_digits)
