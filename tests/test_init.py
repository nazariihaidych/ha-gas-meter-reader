"""End-to-end tests: config flow, upload, review, inbox and reminders."""

from __future__ import annotations

from datetime import timedelta
import io
import os
from pathlib import Path
import re
from unittest.mock import AsyncMock, patch

import aiohttp
from PIL import Image
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.gas_meter_reader.const import (
    CONF_AI_TASK_ENTITY,
    CONF_HOUSE_ID,
    CONF_METER_ID,
    CONF_PROFILE_NAME,
    DOMAIN,
)
from custom_components.gas_meter_reader.ocr import OcrResult

OCR = "custom_components.gas_meter_reader.manager.async_read_with_ai_task"


def _jpeg(exif_time: str | None = None) -> bytes:
    img = Image.new("RGB", (640, 480), "gray")
    exif = Image.Exif()
    if exif_time:
        exif.get_ifd(0x8769)[0x9003] = exif_time
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


async def _setup(hass: HomeAssistant, ai: bool = True) -> MockConfigEntry:
    options = {CONF_METER_ID: "M100"}
    if ai:
        options[CONF_AI_TASK_ENTITY] = "ai_task.test"
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="H-1",
        title="Home",
        data={CONF_HOUSE_ID: "H-1", CONF_PROFILE_NAME: "Home", CONF_METER_ID: "M100"},
        options=options,
    )
    entry.add_to_hass(hass)
    assert await async_setup_component(hass, "http", {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _upload(client, entry_id: str, data: bytes) -> dict:
    form = aiohttp.FormData()
    form.add_field("file", data, filename="IMG_1.jpg", content_type="image/jpeg")
    resp = await client.post(f"/api/{DOMAIN}/upload/{entry_id}", data=form)
    assert resp.status == 200, await resp.text()
    return await resp.json()


async def test_config_flow(hass: HomeAssistant, media_dir: Path) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    with patch("custom_components.gas_meter_reader.async_setup_entry", AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOUSE_ID: "123456", CONF_METER_ID: "No 77-1"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Gas 123456"
    assert result["options"][CONF_METER_ID] == "NO771"

    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    again = await hass.config_entries.flow.async_configure(
        again["flow_id"], {CONF_HOUSE_ID: "123456", CONF_METER_ID: "X"}
    )
    assert again["type"] is FlowResultType.ABORT


async def test_upload_reads_names_and_files_photo(
    hass: HomeAssistant, media_dir: Path, hass_client
) -> None:
    entry = await _setup(hass)
    client = await hass_client()
    ocr = AsyncMock(return_value=OcrResult(value=1234.567, meter_id="M100", readable=True))
    with patch(OCR, ocr):
        rec = await _upload(client, entry.entry_id, _jpeg(exif_time="2026:01:02 03:04:05"))
    await hass.async_block_till_done()

    assert rec["status"] == "ok"
    assert rec["path"] == "H-1/2026/2026-01/2026-01-02/2026-01-02_03-04-05_M100.jpg"
    assert (media_dir / "gas_meter_reader" / rec["path"]).is_file()

    # The model got media-source ids of files inside the media folder.
    attachments = ocr.call_args.args[2]
    assert attachments and all(
        a.media_content_id.startswith("media-source://media_source/local/gas_meter_reader/.work/")
        for a in attachments
    )
    # Crops are cleaned up afterwards.
    work = media_dir / "gas_meter_reader" / ".work" / entry.entry_id
    assert not any(work.iterdir())

    state = hass.states.get("sensor.home_gas_reading")
    assert state.state == "1234.567"
    assert state.attributes["device_class"] == "gas"
    assert state.attributes["state_class"] == "total_increasing"
    assert state.attributes["unit_of_measurement"] == "m³"
    assert hass.states.get("sensor.home_meter_id").state == "M100"
    assert hass.states.get("sensor.home_reading_status").state == "ok"
    assert hass.states.get("image.home_meter_photo") is not None

    photo = await client.get(f"/api/{DOMAIN}/photo/{entry.entry_id}/{rec['id']}")
    assert photo.status == 200
    cal = await client.get(f"/api/{DOMAIN}/calibration_image/{entry.entry_id}?rotation=90")
    assert cal.status == 200
    assert Image.open(io.BytesIO(await cal.read())).size == (480, 640)


async def test_new_meter_id_waits_for_confirmation(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client
) -> None:
    entry = await _setup(hass)
    client = await hass_client()
    with patch(OCR, AsyncMock(return_value=OcrResult(value=500.0, meter_id="M100", readable=True))):
        await _upload(client, entry.entry_id, _jpeg())
    with patch(OCR, AsyncMock(return_value=OcrResult(value=1.5, meter_id="M200", readable=True))):
        rec = await _upload(client, entry.entry_id, _jpeg())
    await hass.async_block_till_done()

    assert rec["status"] == "meter_mismatch"
    assert re.search(r"_M200\.jpg$", rec["path"])
    assert hass.states.get("sensor.home_gas_reading").state == "500.0"
    assert hass.states.get("sensor.home_reading_status").state == "meter_mismatch"

    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id, "record_id": rec["id"], "accept_meter_id": True})
    msg = await ws.receive_json()
    assert msg["success"], msg
    await hass.async_block_till_done()

    assert entry.options[CONF_METER_ID] == "M200"
    assert hass.states.get("sensor.home_meter_id").state == "M200"
    assert hass.states.get("sensor.home_gas_reading").state == "1.5"
    meters = entry.runtime_data.data["meters"]
    assert [m["meter_id"] for m in meters] == ["M100", "M200"]

    await ws.send_json({"id": 2, "type": f"{DOMAIN}/profiles"})
    msg = await ws.receive_json()
    assert msg["result"][0]["meter_id"] == "M200"
    assert msg["result"][0]["pending"] == []


async def test_lower_reading_needs_review_then_correction(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client
) -> None:
    entry = await _setup(hass)
    client = await hass_client()
    with patch(OCR, AsyncMock(return_value=OcrResult(value=500.0, meter_id="M100", readable=True))):
        await _upload(client, entry.entry_id, _jpeg())
    with patch(OCR, AsyncMock(return_value=OcrResult(value=400.0, meter_id="M100", readable=True))):
        rec = await _upload(client, entry.entry_id, _jpeg())
    assert rec["status"] == "needs_review"

    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id, "record_id": rec["id"], "value": "500,25"})
    msg = await ws.receive_json()
    assert msg["success"], msg
    await hass.async_block_till_done()
    assert hass.states.get("sensor.home_gas_reading").state == "500.25"


async def test_manual_mode_without_ai(hass: HomeAssistant, media_dir: Path, hass_client) -> None:
    entry = await _setup(hass, ai=False)
    client = await hass_client()
    rec = await _upload(client, entry.entry_id, _jpeg())
    assert rec["status"] == "awaiting_manual"

    await hass.services.async_call(
        DOMAIN, "set_reading",
        {"config_entry_id": entry.entry_id, "reading": "42.1", "record_id": rec["id"]},
        blocking=True, return_response=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.home_gas_reading").state == "42.1"


async def test_inbox_and_process_photo_service(hass: HomeAssistant, media_dir: Path) -> None:
    entry = await _setup(hass)
    profile = entry.runtime_data
    inbox_file = profile.inbox / "phone.jpg"
    inbox_file.write_bytes(_jpeg())
    old = dt_util.now().timestamp() - 60
    os.utime(inbox_file, (old, old))
    bad = profile.inbox / "broken.jpg"
    bad.write_bytes(b"not an image")
    os.utime(bad, (old, old))

    with patch(OCR, AsyncMock(return_value=OcrResult(value=10.0, meter_id="M100", readable=True))):
        await profile._async_scan_inbox()
        src = media_dir / "drop.jpg"
        src.write_bytes(_jpeg())
        rec = await hass.services.async_call(
            DOMAIN, "process_photo",
            {"config_entry_id": entry.entry_id, "file_path": str(src), "delete_source": True},
            blocking=True, return_response=True,
        )
    assert not inbox_file.exists()
    assert (profile.inbox / "failed" / "broken.jpg").exists()
    assert rec["status"] == "ok"
    assert not src.exists()
    assert [r["source"] for r in profile.records] == ["inbox", "service"]


async def test_reminder(hass: HomeAssistant, media_dir: Path) -> None:
    entry = await _setup(hass)
    profile = entry.runtime_data
    now = dt_util.now()
    assert profile.reminder_due(now)  # no photo yet

    await profile.async_send_reminder()
    await hass.async_block_till_done()
    assert not profile.reminder_due(now + timedelta(hours=2))  # repeats daily
    assert profile.reminder_due(now + timedelta(days=1))

    with patch(OCR, AsyncMock(return_value=OcrResult(value=10.0, meter_id="M100", readable=True))):
        await profile.async_process_photo(_jpeg(), "test")
    assert not profile.reminder_due(now + timedelta(days=10))
    assert profile.reminder_due(now + timedelta(days=31))


async def test_calibration_and_options(hass: HomeAssistant, media_dir: Path, hass_ws_client) -> None:
    entry = await _setup(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({
        "id": 1, "type": f"{DOMAIN}/save_calibration", "entry_id": entry.entry_id,
        "calibration": {"rotation": 90, "integer_digits": 5, "decimal_digits": 3,
                        "regions": {"reading": {"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.1}}},
    })
    msg = await ws.receive_json()
    assert msg["success"], msg
    assert entry.runtime_data.calibration["regions"]["reading"]["w"] == 0.5

    ocr = AsyncMock(return_value=OcrResult(value=10.0, meter_id="M100", readable=True))
    with patch(OCR, ocr):
        await entry.runtime_data.async_process_photo(_jpeg(), "test")
    descriptions = [a.description for a in ocr.call_args.args[2]]
    assert len(descriptions) == 2  # reading crop + full photo (meter id not calibrated)
    assert ocr.call_args.args[3:5] == (5, 3)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_METER_ID: "m-300", "storage_dir": "/somewhere/else"},
    )
    assert result["errors"] == {"storage_dir": "storage_not_allowed"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_METER_ID: "m-300", "engine": "ai_task", CONF_AI_TASK_ENTITY: "ai_task.test",
         "storage_dir": "/somewhere/else"},
    )
    assert result["errors"] == {"storage_dir": "not_in_media_dir"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_METER_ID: "m-300", "storage_dir": ""}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get("sensor.home_meter_id").state == "M300"


async def test_attachments_resolve_through_media_source(hass: HomeAssistant, media_dir: Path) -> None:
    """The ids handed to the AI Task resolve to the real crop files."""
    from homeassistant.components import media_source

    assert await async_setup_component(hass, "media_source", {})
    entry = await _setup(hass)
    seen: list[Path] = []

    async def fake_ocr(hass_, entity_id, attachments, *args):
        for a in attachments:
            media = await media_source.async_resolve_media(hass, a.media_content_id, None)
            assert media.path is not None and media.path.is_file()
            assert media.mime_type == "image/jpeg"
            seen.append(media.path)
        return OcrResult(value=1.0, meter_id="M100", readable=True)

    with patch(OCR, fake_ocr):
        await entry.runtime_data.async_process_photo(_jpeg(), "test")
    assert seen and not any(p.exists() for p in seen)


def test_structure_converts_for_llm_providers() -> None:
    """The answer schema converts to JSON schema the way AI providers do it."""
    import voluptuous as vol
    from voluptuous_openapi import convert

    from homeassistant.helpers import llm, selector

    schema = vol.Schema({
        vol.Required("integer_digits", description="d"): selector.TextSelector(),
        vol.Required("readable"): selector.BooleanSelector(),
    })
    out = convert(schema, custom_serializer=llm.selector_serializer)
    assert out["properties"]["integer_digits"]["type"] == "string"
    assert out["properties"]["readable"]["type"] == "boolean"


async def test_local_engine_learns_then_reads(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client
) -> None:
    """Built-in engine: calibrate, teach two readings, then read on its own."""
    from .meter_images import COUNTER, SERIAL, as_jpeg, meter_photo, region

    entry = await _setup(hass, ai=False)
    assert entry.runtime_data.engine == "local"
    client = await hass_client()
    ws = await hass_ws_client(hass)

    first = await _upload(client, entry.entry_id, as_jpeg(meter_photo("01234567")))
    assert first["status"] == "awaiting_manual"
    assert "Calibrate" in first["reasons"][0]

    await ws.send_json({
        "id": 1, "type": f"{DOMAIN}/save_calibration", "entry_id": entry.entry_id,
        "record_id": first["id"],
        "calibration": {"integer_digits": 5, "decimal_digits": 3,
                        "regions": {"reading": region(COUNTER), "meter_id": region(SERIAL, pad=10)}},
    })
    assert (await ws.receive_json())["success"]

    await ws.send_json({"id": 2, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id,
                        "record_id": first["id"], "value": "01234.567"})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()

    second = await _upload(client, entry.entry_id, as_jpeg(meter_photo("01289345", dx=15)))
    # Digits 8 and 9 were never seen: the guess is held for review and corrected.
    assert second["status"] == "needs_review"
    assert any("8, 9" in r for r in second["reasons"])
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id,
                        "record_id": second["id"], "value": "1289.345"})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    assert all(entry.runtime_data.local.stats()["digits_learned"].values())

    third = await _upload(client, entry.entry_id, as_jpeg(meter_photo("01289412", dx=-20, dy=10)))
    assert third["status"] == "ok", third["reasons"]
    assert third["value"] == pytest.approx(1289.412)
    assert third["ocr"]["details"]["engine"] == "local"
    await hass.async_block_till_done()
    assert hass.states.get("sensor.home_gas_reading").state == "1289.412"

    # A different meter: the serial number area no longer matches.
    fourth = await _upload(
        client, entry.entry_id, as_jpeg(meter_photo("00000120", serial="No 99 0613 2"))
    )
    assert fourth["status"] == "meter_mismatch"
    await ws.send_json({"id": 4, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id,
                        "record_id": fourth["id"], "new_meter_id": "No 990613-2"})
    msg = await ws.receive_json()
    assert msg["success"], msg
    await hass.async_block_till_done()
    assert hass.states.get("sensor.home_meter_id").state == "NO9906132"
    assert hass.states.get("sensor.home_gas_reading").state == "0.12"
    assert entry.runtime_data.local.stats()["meter_reference"] == "NO9906132"


async def test_type_digits_with_time(hass: HomeAssistant, media_dir: Path, hass_ws_client) -> None:
    entry = await _setup(hass, ai=False)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/manual_reading", "entry_id": entry.entry_id,
                        "value": "00321,5", "taken_at": "2026-12-20T08:30"})
    msg = await ws.receive_json()
    assert msg["success"], msg
    assert msg["result"]["taken_at"].startswith("2026-12-20T08:30")
    assert msg["result"]["path"] is None
    await hass.async_block_till_done()
    assert hass.states.get("sensor.home_gas_reading").state == "321.5"

    await ws.send_json({"id": 2, "type": f"{DOMAIN}/manual_reading", "entry_id": entry.entry_id,
                        "value": "1", "taken_at": "2999-01-01T00:00"})
    assert not (await ws.receive_json())["success"]



async def _local_profile_with_learned_meter(hass, client, ws, entry):
    """Calibrate and teach all ten digits on meter M100."""
    from .meter_images import COUNTER, SERIAL, as_jpeg, meter_photo, region

    first = await _upload(client, entry.entry_id, as_jpeg(meter_photo("01234567")))
    await ws.send_json({
        "id": 100, "type": f"{DOMAIN}/save_calibration", "entry_id": entry.entry_id,
        "record_id": first["id"],
        "calibration": {"integer_digits": 5, "decimal_digits": 3,
                        "regions": {"reading": region(COUNTER), "meter_id": region(SERIAL, pad=10)}},
    })
    assert (await ws.receive_json())["success"]
    await ws.send_json({"id": 101, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id,
                        "record_id": first["id"], "value": "1234.567"})
    assert (await ws.receive_json())["success"]
    second = await _upload(client, entry.entry_id, as_jpeg(meter_photo("01289345", dx=8)))
    await ws.send_json({"id": 102, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id,
                        "record_id": second["id"], "value": "1289.345"})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    assert all(entry.runtime_data.local.stats()["digits_learned"].values())


async def _profile(ws, entry_id: str, msg_id: int) -> dict:
    await ws.send_json({"id": msg_id, "type": f"{DOMAIN}/profiles"})
    return next(p for p in (await ws.receive_json())["result"] if p["entry_id"] == entry_id)


async def test_same_model_meter_keeps_calibration(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client
) -> None:
    """Meter replaced by the same model: its first photo lines up, nothing to redo."""
    from .meter_images import as_jpeg, meter_photo

    entry = await _setup(hass, ai=False)
    client, ws = await hass_client(), await hass_ws_client(hass)
    await _local_profile_with_learned_meter(hass, client, ws, entry)

    await ws.send_json({"id": 201, "type": f"{DOMAIN}/set_meter_id", "entry_id": entry.entry_id,
                        "meter_id": "M200", "same_model": True})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    assert (await _profile(ws, entry.entry_id, 202))["local"]["recalibrate"]

    rec = await _upload(client, entry.entry_id, as_jpeg(meter_photo("00000012", serial="SN 5550 1212", dx=10)))
    assert rec["status"] == "ok", rec["reasons"]
    assert rec["value"] == pytest.approx(0.012)
    await hass.async_block_till_done()
    local = (await _profile(ws, entry.entry_id, 203))["local"]
    assert not local["recalibrate"]
    assert local["calibrated_for"] == "M200"
    assert local["meter_reference"] == "M200"


async def test_different_model_meter_needs_recalibration(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client
) -> None:
    """A different-looking meter: digits forgotten, banner, recalibrate, learn only new photos."""
    from .meter_images import OTHER_COUNTER, as_jpeg, meter_photo, region

    entry = await _setup(hass, ai=False)
    client, ws = await hass_client(), await hass_ws_client(hass)
    await _local_profile_with_learned_meter(hass, client, ws, entry)
    old_photos = [r["id"] for r in entry.runtime_data.records]

    await ws.send_json({"id": 201, "type": f"{DOMAIN}/set_meter_id", "entry_id": entry.entry_id,
                        "meter_id": "BK-777", "same_model": False})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    local = (await _profile(ws, entry.entry_id, 202))["local"]
    assert local["recalibrate"]
    assert not any(local["digits_learned"].values())

    new = await _upload(client, entry.entry_id, as_jpeg(meter_photo("00012345", model="BK")))
    assert new["status"] != "ok"
    await ws.send_json({"id": 203, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id,
                        "record_id": new["id"], "value": "12.345"})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    # Its photo does not line up with the old meter's calibration: still asks.
    local = (await _profile(ws, entry.entry_id, 204))["local"]
    assert local["recalibrate"]
    assert not any(local["digits_learned"].values())

    await ws.send_json({
        "id": 205, "type": f"{DOMAIN}/save_calibration", "entry_id": entry.entry_id,
        "record_id": new["id"],
        "calibration": {"regions": {"reading": region(OTHER_COUNTER), "meter_id": None}},
    })
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done(wait_background_tasks=True)  # re-learning
    local = (await _profile(ws, entry.entry_id, 206))["local"]
    assert not local["recalibrate"]
    assert local["calibrated_for"] == "BK777"
    # Learned from the new meter's photo only: 0,1,2,3,4,5 seen; 6-9 only on old photos.
    learned = local["digits_learned"]
    assert all(learned[str(d)] for d in range(6))
    assert not any(learned[str(d)] for d in (6, 7, 8, 9))
    assert all(r["meter_id"] == "M100" for r in entry.runtime_data.records if r["id"] in old_photos)


async def test_keep_calibration_action(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client
) -> None:
    entry = await _setup(hass, ai=False)
    client, ws = await hass_client(), await hass_ws_client(hass)
    await _local_profile_with_learned_meter(hass, client, ws, entry)
    await hass.services.async_call(
        DOMAIN, "set_meter_id", {"config_entry_id": entry.entry_id, "meter_id": "M300"}, blocking=True
    )
    assert (await _profile(ws, entry.entry_id, 201))["local"]["recalibrate"]
    await ws.send_json({"id": 202, "type": f"{DOMAIN}/learning", "entry_id": entry.entry_id,
                        "action": "keep_calibration"})
    assert (await ws.receive_json())["success"]
    assert not (await _profile(ws, entry.entry_id, 203))["local"]["recalibrate"]


async def test_different_model_never_adopts_automatically(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client
) -> None:
    """Even a photo that lines up well does not replace an explicit recalibration."""
    from .meter_images import as_jpeg, meter_photo

    entry = await _setup(hass, ai=False)
    client, ws = await hass_client(), await hass_ws_client(hass)
    await _local_profile_with_learned_meter(hass, client, ws, entry)
    await ws.send_json({"id": 300, "type": f"{DOMAIN}/set_meter_id", "entry_id": entry.entry_id,
                        "meter_id": "M900", "same_model": False})
    assert (await ws.receive_json())["success"]

    rec = await _upload(client, entry.entry_id, as_jpeg(meter_photo("00000042", serial="SN 9")))
    await ws.send_json({"id": 301, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id,
                        "record_id": rec["id"], "value": "0.42"})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    local = (await _profile(ws, entry.entry_id, 302))["local"]
    assert local["recalibrate"]
    assert not any(local["digits_learned"].values())

    await ws.send_json({"id": 303, "type": f"{DOMAIN}/learning", "entry_id": entry.entry_id,
                        "action": "keep_calibration"})
    assert (await ws.receive_json())["success"]
    assert not (await _profile(ws, entry.entry_id, 304))["local"]["recalibrate"]


async def test_level_command_straightens_and_moves_boxes(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client
) -> None:
    from .meter_images import COUNTER, as_jpeg, meter_photo, region

    entry = await _setup(hass, ai=False)
    client, ws = await hass_client(), await hass_ws_client(hass)
    rec = await _upload(client, entry.entry_id, as_jpeg(meter_photo("01234567", angle=5)))

    await ws.send_json({"id": 1, "type": f"{DOMAIN}/level", "entry_id": entry.entry_id,
                        "record_id": rec["id"], "rotation": 0, "from_tilt": 0})
    msg = await ws.receive_json()
    assert msg["success"], msg
    assert msg["result"]["tilt"] == pytest.approx(-5, abs=0.5)

    box = region(COUNTER)
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/level", "entry_id": entry.entry_id,
                        "record_id": rec["id"], "rotation": 0, "from_tilt": 0, "to_tilt": 3,
                        "regions": {"reading": box}})
    moved = (await ws.receive_json())["result"]
    assert moved["tilt"] == 3
    assert moved["regions"]["reading"]["x"] != pytest.approx(box["x"])

    await ws.send_json({"id": 3, "type": f"{DOMAIN}/save_calibration", "entry_id": entry.entry_id,
                        "record_id": rec["id"],
                        "calibration": {"tilt": -5, "integer_digits": 5, "decimal_digits": 3,
                                        "regions": {"reading": box}}})
    assert (await ws.receive_json())["success"]
    assert entry.runtime_data.calibration["tilt"] == -5
    assert entry.runtime_data.local.reference.tilt == -5

    img = await client.get(f"/api/{DOMAIN}/calibration_image/{entry.entry_id}?tilt=-5")
    assert img.status == 200
    # Levelled with expand: bigger than the 1200x900 photo.
    assert Image.open(io.BytesIO(await img.read())).size[0] > 1200


async def test_fit_warning_after_repeated_conflicts(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client
) -> None:
    """Two confirmed photos the reader cannot learn from raise a calibration warning."""
    from homeassistant.components import persistent_notification as pn

    from .meter_images import COUNTER, as_jpeg, meter_photo, region

    entry = await _setup(hass, ai=False)
    profile = entry.runtime_data
    client, ws = await hass_client(), await hass_ws_client(hass)
    rec = await _upload(client, entry.entry_id, as_jpeg(meter_photo("01234567")))
    cal = {"integer_digits": 5, "decimal_digits": 3, "regions": {"reading": region(COUNTER)}}
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/save_calibration", "entry_id": entry.entry_id,
                        "record_id": rec["id"], "calibration": cal})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert profile.summary()["local"]["box_fit_ok"]

    await profile._async_track_fit("conflict")
    assert not profile.summary()["local"]["fit_warning"]
    await profile._async_track_fit("weak_alignment")  # does not count either way
    await profile._async_track_fit("conflict")
    assert profile.summary()["local"]["fit_warning"]
    notes = pn._async_get_or_create_notifications(hass)
    assert f"{DOMAIN}_{entry.entry_id}_fit" in notes

    # Saving the calibration again clears it (and starts learning afresh).
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/save_calibration", "entry_id": entry.entry_id,
                        "record_id": rec["id"], "calibration": cal})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not profile.summary()["local"]["fit_warning"]
    assert f"{DOMAIN}_{entry.entry_id}_fit" not in pn._async_get_or_create_notifications(hass)


async def test_non_admin_cannot_change_meter_through_resolve(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client, hass_admin_user
) -> None:
    from .meter_images import as_jpeg, meter_photo

    entry = await _setup(hass, ai=False)
    client = await hass_client()
    rec = await _upload(client, entry.entry_id, as_jpeg(meter_photo("01234567")))
    meter_before = entry.runtime_data.meter_id
    hass_admin_user.groups = []  # now a plain user
    ws = await hass_ws_client(hass)

    for i, opts in enumerate(({"new_meter_id": "NEW1", "same_model": False}, {"accept_meter_id": True}), 1):
        await ws.send_json({"id": i, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id,
                            "record_id": rec["id"], **opts})
        msg = await ws.receive_json()
        assert not msg["success"] and msg["error"]["code"] == "unauthorized"
    assert entry.runtime_data.meter_id == meter_before

    # A plain reading confirmation still works.
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id,
                        "record_id": rec["id"], "value": "1234.567"})
    assert (await ws.receive_json())["success"]


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf", "20"])
async def test_non_finite_tilt_refused(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client, bad: str
) -> None:
    from .meter_images import as_jpeg, meter_photo

    entry = await _setup(hass, ai=False)
    client, ws = await hass_client(), await hass_ws_client(hass)
    rec = await _upload(client, entry.entry_id, as_jpeg(meter_photo("01234567")))

    resp = await client.get(f"/api/{DOMAIN}/calibration_image/{entry.entry_id}?tilt={bad}")
    assert resp.status == 400

    value = bad  # as a string: a bare NaN is not valid JSON, but float("nan") works
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/save_calibration", "entry_id": entry.entry_id,
                        "record_id": rec["id"], "calibration": {"tilt": value}})
    assert not (await ws.receive_json())["success"]
    for i, key in ((2, "from_tilt"), (3, "to_tilt")):
        await ws.send_json({"id": i, "type": f"{DOMAIN}/level", "entry_id": entry.entry_id,
                            "record_id": rec["id"], "rotation": 0, key: value})
        assert not (await ws.receive_json())["success"]


async def test_correcting_a_saved_reading_fixes_energy_statistics(
    recorder_mock, hass: HomeAssistant, media_dir: Path, freezer
) -> None:
    """The statistics are adjusted for the time the wrong value was shown."""
    from unittest.mock import MagicMock

    from homeassistant.components.recorder import get_instance

    from pytest_homeassistant_custom_component.components.recorder.common import (
        async_wait_recording_done,
    )

    freezer.move_to("2026-12-20 09:02:00+00:00")
    entry = await _setup(hass, ai=False)
    profile = entry.runtime_data
    await profile.async_add_manual_reading(100.0)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    freezer.move_to("2026-12-20 09:12:00+00:00")
    wrong = await profile.async_add_manual_reading(105.0)  # saved with a wrong value
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    assert hass.states.get("sensor.home_gas_reading").state == "105.0"

    freezer.move_to("2026-12-20 11:47:00+00:00")
    # Through the profile: a websocket login token would expire with the moved clock.
    result = await profile.async_resolve(wrong["id"], 103.0)
    assert result["energy_fix"] == "scheduled"
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    assert hass.states.get("sensor.home_gas_reading").state == "103.0"

    instance = get_instance(hass)
    adjust = MagicMock()
    instance.async_adjust_statistics = adjust
    # Not yet: the hour of the correction has not been compiled.
    freezer.move_to("2026-12-20 12:05:00+00:00")
    await profile._async_energy_tick()
    adjust.assert_not_called()
    assert len(profile.data["energy_fixes"]) == 1

    freezer.move_to("2026-12-20 12:15:00+00:00")
    await profile._async_energy_tick()
    assert adjust.call_count == 2
    (sid1, start, add, unit1), (sid2, end, sub, _) = (c.args for c in adjust.call_args_list)
    assert sid1 == sid2 == "sensor.home_gas_reading"
    assert (start.hour, start.minute, end.hour, end.minute) == (9, 10, 11, 45)
    assert add == pytest.approx(-2.0) and sub == pytest.approx(2.0)
    assert unit1 == "m³"
    assert profile.data["energy_fixes"] == []


async def test_reject_saved_reading_and_corrected_drums(
    hass: HomeAssistant, media_dir: Path
) -> None:
    entry = await _setup(hass, ai=False)
    profile = entry.runtime_data
    profile.data["calibration"] = {**profile.data["calibration"], "integer_digits": 5, "decimal_digits": 2}
    rec = {"ocr": {"raw_reading": "0600556"}, "taken_at": "2026-12-20T09:00:00+00:00"}
    assert profile._corrected_drums(rec, 6005.59) == [6]
    assert profile._corrected_drums(rec, 6005.56) == []
    assert profile._corrected_drums(rec, 7116.99) == []  # 4 drums: a typo or another photo
    assert profile._corrected_drums({"ocr": None}, 6005.59) == []

    # Without the recorder, the person is told the statistics can't be fixed.
    first = await profile.async_add_manual_reading(100.0)
    second = await profile.async_add_manual_reading(105.0)
    assert first["id"] != second["id"]
    result = await profile.async_resolve(second["id"], reject=True)
    assert result["energy_fix"] == "unavailable"
    assert profile.last_accepted["value"] == 100.0


async def test_photo_folder_moves_photos(
    hass: HomeAssistant, media_dir: Path, tmp_path: Path, hass_client, hass_ws_client, hass_admin_user
) -> None:
    """Changing the photo folder moves the house's photos; History keeps working."""
    nas = tmp_path / "nas"
    nas.mkdir()
    hass.config.media_dirs = {"local": str(media_dir), "nas": str(nas)}
    entry = await _setup(hass, ai=False)
    profile = entry.runtime_data
    client = await hass_client()
    rec = await _upload(client, entry.entry_id, _jpeg("2026:12:20 10:00:00"))
    old_file = profile.abs_path(rec)
    assert old_file.is_file() and old_file.is_relative_to(media_dir)

    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/set_storage", "entry_id": entry.entry_id,
                        "folder": f"{nas}/gas"})
    msg = await ws.receive_json()
    assert msg["success"], msg
    assert msg["result"]["moved"] == 1 and msg["result"]["left"] == 0
    new_file = profile.abs_path(profile.record(rec["id"]))
    assert new_file == nas / "gas" / rec["path"] and new_file.is_file()
    assert not old_file.exists()
    assert not (media_dir / "gas_meter_reader" / "H-1").exists()  # emptied folders removed
    assert (nas / "gas" / "H-1" / "inbox").is_dir()
    resp = await client.get(f"/api/{DOMAIN}/photo/{entry.entry_id}/{rec['id']}")
    assert resp.status == 200

    # From the options, back to the default: the photos come along again.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_METER_ID: "M100", "storage_dir": ""}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert profile.abs_path(profile.record(rec["id"])) == old_file and old_file.is_file()
    assert profile.data["storage_root"] == str(media_dir / "gas_meter_reader")

    # Inside the current house folder: refused, nothing moves.
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/set_storage", "entry_id": entry.entry_id,
                        "folder": f"{media_dir}/gas_meter_reader/H-1/sub"})
    msg = await ws.receive_json()
    assert not msg["success"] and "inside" in msg["error"]["message"]

    # Only administrators.
    hass_admin_user.groups = []
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/set_storage", "entry_id": entry.entry_id,
                        "folder": f"{nas}/gas"})
    msg = await ws.receive_json()
    assert not msg["success"] and msg["error"]["code"] == "unauthorized"
    assert old_file.is_file()


async def test_photo_folder_rules(hass: HomeAssistant, media_dir: Path, tmp_path: Path) -> None:
    from custom_components.gas_meter_reader.manager import storage_dir_error

    share = tmp_path / "share"
    share.mkdir()
    hass.config.allowlist_external_dirs = {str(media_dir), str(share)}
    assert storage_dir_error(hass, f"{media_dir}/x", "ai_task") is None
    assert storage_dir_error(hass, f"{share}/gas", "local") is None
    assert storage_dir_error(hass, f"{share}/gas", "ai_task") == "not_in_media_dir"
    assert storage_dir_error(hass, "/etc/gas", "local") == "storage_not_allowed"
    assert storage_dir_error(hass, "media/gas", "local") == "storage_not_absolute"
    assert storage_dir_error(hass, "", "ai_task") is None  # the default

    # Chosen when the profile is created.
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    data = {CONF_HOUSE_ID: "H-9", CONF_METER_ID: "M9", "engine": "local"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**data, "storage_dir": "/etc/gas"}
    )
    assert result["errors"] == {"storage_dir": "storage_not_allowed"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**data, "storage_dir": f"{share}/gas"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    profile = result["result"].runtime_data
    assert profile.inbox == share / "gas" / "H-9" / "inbox" and profile.inbox.is_dir()


async def test_delete_reading(
    hass: HomeAssistant, media_dir: Path, hass_client, hass_ws_client, hass_admin_user
) -> None:
    entry = await _setup(hass, ai=False)
    profile = entry.runtime_data
    client = await hass_client()
    ws = await hass_ws_client(hass)
    first = await profile.async_add_manual_reading(100.0, dt_util.parse_datetime("2026-12-01T10:00:00+00:00"))
    photo = await _upload(client, entry.entry_id, _jpeg("2026:12:20 10:00:00"))
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/resolve", "entry_id": entry.entry_id,
                        "record_id": photo["id"], "value": "105"})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    assert hass.states.get("sensor.home_gas_reading").state == "105.0"
    file = profile.abs_path(profile.record(photo["id"]))
    assert file.is_file()

    await ws.send_json({"id": 2, "type": f"{DOMAIN}/usage", "entry_id": entry.entry_id})
    usage = (await ws.receive_json())["result"]
    assert usage["readings"] == 2 and usage["photos"] == 1 and usage["photo_bytes"] > 0

    # Deleting the saved photo reading: gone with its file and empty day folders.
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/delete", "entry_id": entry.entry_id,
                        "record_id": photo["id"]})
    msg = await ws.receive_json()
    assert msg["success"], msg
    assert msg["result"]["photo_deleted"] is True
    assert msg["result"]["energy_fix"] == "unavailable"  # no recorder in this test
    assert not file.exists() and not file.parent.exists()
    assert (media_dir / "gas_meter_reader" / "H-1" / "inbox").is_dir()  # the rest stays
    assert [r["id"] for r in profile.records] == [first["id"]]
    await hass.async_block_till_done()
    assert hass.states.get("sensor.home_gas_reading").state == "100.0"

    # Keeping the photo file.
    again = await _upload(client, entry.entry_id, _jpeg("2026:12:21 10:00:00"))
    kept = profile.abs_path(again)
    await ws.send_json({"id": 4, "type": f"{DOMAIN}/delete", "entry_id": entry.entry_id,
                        "record_id": again["id"], "delete_photo": False})
    msg = await ws.receive_json()
    assert msg["success"] and msg["result"]["photo_deleted"] is False and kept.is_file()

    # Only administrators.
    hass_admin_user.groups = []
    await ws.send_json({"id": 5, "type": f"{DOMAIN}/delete", "entry_id": entry.entry_id,
                        "record_id": first["id"]})
    msg = await ws.receive_json()
    assert not msg["success"] and msg["error"]["code"] == "unauthorized"
    assert len(profile.records) == 1


async def test_history_is_never_trimmed(hass: HomeAssistant, media_dir: Path) -> None:
    entry = await _setup(hass, ai=False)
    profile = entry.runtime_data
    template = await profile.async_add_manual_reading(1.0)
    profile.records.extend({**template, "id": f"r{i}"} for i in range(2500))
    await profile.async_add_manual_reading(2.0)
    assert len(profile.records) == 2502


async def test_history_pages(hass: HomeAssistant, media_dir: Path, hass_ws_client) -> None:
    entry = await _setup(hass, ai=False)
    profile = entry.runtime_data
    start = dt_util.parse_datetime("2026-01-01T10:00:00+00:00")
    for day in range(30):
        await profile.async_add_manual_reading(float(day), start + timedelta(days=day))
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/history", "entry_id": entry.entry_id,
                        "limit": 25, "offset": 25})
    page = (await ws.receive_json())["result"]
    assert [r["value"] for r in page] == [4.0, 3.0, 2.0, 1.0, 0.0]
    assert profile.summary()["readings"] == 30
