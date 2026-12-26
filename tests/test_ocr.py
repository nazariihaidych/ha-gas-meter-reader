"""Tests for parsing the AI answer and judging a reading."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from custom_components.gas_meter_reader.const import (
    STATUS_METER_MISMATCH,
    STATUS_NEEDS_REVIEW,
    STATUS_OCR_FAILED,
    STATUS_OK,
)
from custom_components.gas_meter_reader.ocr import (
    Attachment,
    OcrResult,
    build_instructions,
    judge_reading,
    parse_ai_answer,
    parse_manual_reading,
)

T0 = datetime(2026, 1, 1, 12, 0)


def test_parse_answer() -> None:
    res = parse_ai_answer(
        {"integer_digits": "01234", "fraction_digits": "567", "meter_id": "No 98-76", "readable": True},
        5,
        3,
    )
    assert res.value == pytest.approx(1234.567)
    assert res.meter_id == "NO9876"
    assert res.raw_reading == "01234.567"
    assert not res.errors


def test_parse_answer_wrong_digit_count() -> None:
    res = parse_ai_answer({"integer_digits": "1234", "fraction_digits": "5", "meter_id": "", "readable": True}, 5, 3)
    assert len(res.errors) == 2
    assert res.value == pytest.approx(1234.5)


def test_parse_answer_unreadable() -> None:
    res = parse_ai_answer({"integer_digits": "", "fraction_digits": "", "meter_id": "1"}, None, 3)
    assert res.value is None
    assert not res.readable
    assert parse_ai_answer("nonsense", None, 3).errors


def test_manual_reading() -> None:
    assert parse_manual_reading("01234,567") == pytest.approx(1234.567)
    assert parse_manual_reading(12.5) == 12.5
    with pytest.raises(ValueError):
        parse_manual_reading("12a")


def _ocr(value: float, meter: str = "M1") -> OcrResult:
    return OcrResult(value=value, meter_id=meter, readable=True)


def test_judge_ok() -> None:
    assert judge_reading(_ocr(110), "M1", 100, T0, T0 + timedelta(days=10), 50).status == STATUS_OK


def test_judge_first_reading() -> None:
    assert judge_reading(_ocr(5), "M1", None, None, T0, 50).status == STATUS_OK


def test_judge_lower_than_before() -> None:
    v = judge_reading(_ocr(99), "M1", 100, T0, T0 + timedelta(days=1), 50)
    assert v.status == STATUS_NEEDS_REVIEW


def test_judge_too_much_per_day() -> None:
    v = judge_reading(_ocr(1100), "M1", 100, T0, T0 + timedelta(days=10), 50)
    assert v.status == STATUS_NEEDS_REVIEW
    assert "m³/day" in v.reasons[0]


def test_judge_meter_mismatch() -> None:
    assert judge_reading(_ocr(5, "M2"), "M1", 100, T0, T0, 50).status == STATUS_METER_MISMATCH


def test_judge_no_meter_id_on_photo_is_fine() -> None:
    assert judge_reading(_ocr(101, ""), "M1", 100, T0, T0 + timedelta(days=1), 50).status == STATUS_OK


def test_judge_failed() -> None:
    assert judge_reading(OcrResult(errors=["x"]), "M1", None, None, T0, 50).status == STATUS_OCR_FAILED


def test_instructions_mention_attachments_and_digits() -> None:
    text = build_instructions([Attachment("a", "Close-up")], 5, 3, "under the counter", "M1")
    assert "1. Close-up" in text
    assert "5 whole-number digits" in text
    assert "under the counter" in text
    assert "M1" in text
