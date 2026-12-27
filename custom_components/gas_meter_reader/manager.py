"""One gas meter profile: a house gas id, its current meter, photos and readings."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import copy
from datetime import datetime, timedelta
from functools import partial
import json
import logging
from pathlib import Path
import shutil
import time
from typing import Any
import uuid

from homeassistant.components import persistent_notification
from homeassistant.const import UnitOfVolume
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import energy, photo as ph
from .const import (
    ALLOWED_EXTENSIONS,
    CONF_AI_TASK_ENTITY,
    CONF_AUTO_SWITCH_METER,
    CONF_ENGINE,
    CONF_HOUSE_ID,
    CONF_MAX_DAILY_CONSUMPTION,
    CONF_METER_ID,
    CONF_NOTIFY_SERVICES,
    CONF_PERSISTENT_NOTIFICATION,
    CONF_PROFILE_NAME,
    CONF_REMINDER_ENABLED,
    CONF_REMINDER_INTERVAL_DAYS,
    CONF_REMINDER_REPEAT_DAYS,
    CONF_REMINDER_TIME,
    CONF_STORAGE_DIR,
    CONF_USE_EXIF_TIME,
    DEFAULT_AUTO_SWITCH_METER,
    DEFAULT_CALIBRATION,
    DEFAULT_MAX_DAILY_CONSUMPTION,
    DEFAULT_PERSISTENT_NOTIFICATION,
    DEFAULT_REMINDER_ENABLED,
    DEFAULT_REMINDER_INTERVAL_DAYS,
    DEFAULT_REMINDER_REPEAT_DAYS,
    DEFAULT_REMINDER_TIME,
    DEFAULT_USE_EXIF_TIME,
    DOMAIN,
    ENGINE_AI_TASK,
    FIT_CONFLICTS_TO_WARN,
    ENGINE_LOCAL,
    ENGINE_MANUAL,
    INBOX_DIR,
    INBOX_SCAN_INTERVAL_SECONDS,
    MODEL_DIR,
    PANEL_URL,
    PENDING_STATUSES,
    REGION_METER_ID,
    REGION_READING,
    REGIONS,
    SIGNAL_UPDATED,
    STATUS_AWAITING_MANUAL,
    STATUS_METER_MISMATCH,
    STATUS_OCR_FAILED,
    STATUS_OK,
    STATUS_REJECTED,
    STORAGE_SUBDIR,
    STORE_VERSION,
    WORK_DIR,
)
from .local_reader import LocalReader, digit_labels
from .ocr import Attachment, OcrResult, async_read_with_ai_task, judge_reading

_LOGGER = logging.getLogger(__name__)
_STORAGE_ERRORS = {
    "storage_not_absolute": "Enter the full path of the folder, starting with /",
    "not_in_media_dir": "The AI Task can only read photos inside a media folder",
    "storage_not_allowed": "Use a media folder, or a folder in allowlist_external_dirs",
}
# Drums a single correction may teach the built-in reader (see _corrected_drums).
MAX_CORRECTED_DRUMS = 3

# Photos for the model: big enough for small serial numbers, small enough to be cheap.
_FULL_PHOTO_MAX_SIDE = 1600
_CROP_MAX_SIDE = 1200
_STORED_PHOTO_MAX_SIDE = 3000


def default_storage_dir(hass: HomeAssistant) -> str:
    """Default storage root: <first media dir>/gas_meter_reader."""
    media_dirs = hass.config.media_dirs or {"local": hass.config.path("media")}
    base = media_dirs.get("local") or next(iter(media_dirs.values()))
    return str(Path(base) / STORAGE_SUBDIR)


def _inside(path: Path, folder: str | Path) -> bool:
    try:
        path.relative_to(Path(folder).resolve())
    except ValueError:
        return False
    return True


def storage_dir_error(hass: HomeAssistant, folder: str, engine: str) -> str | None:
    """Why a photo folder can't be used (a translation key), or None.

    A media folder (which includes network storage added for media) works for
    every engine and shows the photos in Media. A folder in
    allowlist_external_dirs works too, but not for the AI Task, which only sees
    media folders.
    """
    if not folder:
        return None
    path = Path(folder)
    if not path.is_absolute():
        return "storage_not_absolute"
    resolved = path.resolve()
    if any(_inside(resolved, m) for m in (hass.config.media_dirs or {}).values()):
        return None
    if engine == ENGINE_AI_TASK:
        return "not_in_media_dir"
    if any(_inside(resolved, d) for d in hass.config.allowlist_external_dirs):
        return None
    return "storage_not_allowed"


def _delete_photo(path: Path, root: Path) -> bool:
    """Delete a photo and the day/month/year folders it leaves empty."""
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    folder = path.parent
    root = root.resolve()
    while folder.resolve() != root and folder.resolve().is_relative_to(root):
        try:
            folder.rmdir()  # only when empty
        except OSError:
            break
        folder = folder.parent
    return True


def _folder_usage(folder: Path) -> tuple[int, int]:
    """(photos, bytes) below folder, not counting the inbox."""
    count = size = 0
    if folder.is_dir():
        for path in folder.rglob("*"):
            if path.is_file() and INBOX_DIR not in path.relative_to(folder).parts[:1]:
                if path.suffix.lower() in ALLOWED_EXTENSIONS:
                    count += 1
                size += path.stat().st_size
    return count, size


def nested_house_folders(old_root: Path, new_root: Path, house: str) -> bool:
    """Whether one house folder would be inside the other (photos can't move then)."""
    old, new = (old_root / house).resolve(), (new_root / house).resolve()
    return old != new and (new.is_relative_to(old) or old.is_relative_to(new))


def _move_tree(old: Path, new: Path) -> tuple[int, int]:
    """Move every file below old to the same place below new; (moved, left)."""
    moved = left = 0
    if not old.is_dir():
        return 0, 0
    for src in sorted(p for p in old.rglob("*") if p.is_file()):
        dst = new / src.relative_to(old)
        if dst.exists():
            left += 1  # never overwrite; the record still points at the old name
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        moved += 1
    for folder in sorted((p for p in old.rglob("*") if p.is_dir()), reverse=True):
        with contextlib.suppress(OSError):
            folder.rmdir()  # only empty ones
    with contextlib.suppress(OSError):
        old.rmdir()
    return moved, left


def media_source_id(hass: HomeAssistant, path: Path) -> str | None:
    """media-source:// id of a file inside one of the media dirs, else None."""
    resolved = path.resolve()
    for key, folder in (hass.config.media_dirs or {}).items():
        try:
            rel = resolved.relative_to(Path(folder).resolve())
        except ValueError:
            continue
        return f"media-source://media_source/{key}/{rel.as_posix()}"
    return None


class GasMeterProfile:
    """State and behaviour of one profile (one config entry)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Set up the profile; call async_load before use."""
        self.hass = hass
        self.entry = entry
        self._store: Store[dict[str, Any]] = Store(
            hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self.data: dict[str, Any] = {}
        self._lock = asyncio.Lock()
        self._unsubs: list[Callable[[], None]] = []
        self._inbox_busy = False
        self.local = LocalReader(Path(hass.config.path(".storage", MODEL_DIR, entry.entry_id)))

    # ----------------------------------------------------------------- settings

    def option(self, key: str, default: Any) -> Any:
        """Option value, falling back to entry data, then the default."""
        if key in self.entry.options:
            return self.entry.options[key]
        return self.entry.data.get(key, default)

    @property
    def entry_id(self) -> str:
        """Config entry id."""
        return self.entry.entry_id

    @property
    def house_id(self) -> str:
        """Gas account / house id this profile belongs to."""
        return str(self.entry.data[CONF_HOUSE_ID])

    @property
    def name(self) -> str:
        """Display name."""
        return str(self.entry.data.get(CONF_PROFILE_NAME) or f"Gas {self.house_id}")

    @property
    def meter_id(self) -> str:
        """Id of the meter currently installed."""
        return ph.normalize_meter_id(self.option(CONF_METER_ID, ""))

    @property
    def engine(self) -> str:
        """How photos are read: local, ai_task or manual."""
        default = ENGINE_AI_TASK if self.option(CONF_AI_TASK_ENTITY, None) else ENGINE_LOCAL
        return str(self.option(CONF_ENGINE, default) or default)

    @property
    def storage_root(self) -> Path:
        """Root folder for all profiles' photos."""
        return Path(self.option(CONF_STORAGE_DIR, "") or default_storage_dir(self.hass))

    @property
    def house_root(self) -> Path:
        """Folder of this house's photos."""
        return self.storage_root / ph.safe_component(self.house_id)

    @property
    def inbox(self) -> Path:
        """Drop photos here (for example with Media > Upload) to have them read."""
        return self.house_root / INBOX_DIR

    @property
    def work_dir(self) -> Path:
        """Scratch folder for image crops sent to the model."""
        return self.storage_root / WORK_DIR / self.entry_id

    @property
    def calibration(self) -> dict[str, Any]:
        """Rotation, crop regions and digit counts."""
        return self.data["calibration"]

    @property
    def records(self) -> list[dict[str, Any]]:
        """All readings, oldest first."""
        return self.data["records"]

    # ---------------------------------------------------------------- lifecycle

    async def async_load(self) -> None:
        """Load stored state and start timers."""
        stored = await self._store.async_load() or {}
        await self.hass.async_add_executor_job(self.local.load)
        calibration = copy.deepcopy(DEFAULT_CALIBRATION)
        calibration.update(stored.get("calibration") or {})
        calibration["regions"] = {
            **DEFAULT_CALIBRATION["regions"],
            **(calibration.get("regions") or {}),
        }
        self.data = {
            "calibration": calibration,
            "records": stored.get("records") or [],
            "meters": stored.get("meters") or [],
            "last_reminder": stored.get("last_reminder"),
            "recalibrate_required": bool(stored.get("recalibrate_required")),
            # Energy statistics to correct after a saved reading changed (energy.py).
            "energy_fixes": list(stored.get("energy_fixes") or []),
            "learn_conflicts": int(stored.get("learn_conflicts") or 0),
            # The photo folder the photos are in; when the option changes they are moved.
            "storage_root": stored.get("storage_root"),
            "fit_warning": bool(stored.get("fit_warning")),
        }
        if not self.data["meters"] and self.meter_id:
            self.data["meters"].append(
                {"meter_id": self.meter_id, "since": dt_util.now().isoformat()}
            )
            await self._async_save()
        if not self.data["storage_root"]:
            self.data["storage_root"] = str(self.storage_root)
        elif self.data["storage_root"] != str(self.storage_root):
            # Changed while Home Assistant was stopped (e.g. a restored backup).
            await self._async_follow_storage_root()
        await self.hass.async_add_executor_job(self._make_folders)
        self._start_timers()

    def _make_folders(self) -> None:
        self.inbox.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)

    def _start_timers(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []
        reminder_at = dt_util.parse_time(
            str(self.option(CONF_REMINDER_TIME, DEFAULT_REMINDER_TIME))
        ) or dt_util.parse_time(DEFAULT_REMINDER_TIME)
        assert reminder_at is not None
        self._unsubs.append(
            async_track_time_change(
                self.hass,
                self._async_reminder_tick,
                hour=reminder_at.hour,
                minute=reminder_at.minute,
                second=0,
            )
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass,
                self._async_scan_inbox,
                timedelta(seconds=INBOX_SCAN_INTERVAL_SECONDS),
            )
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._async_energy_tick, timedelta(minutes=10)
            )
        )

    async def async_options_updated(self) -> None:
        """Options changed: record a meter replacement, move photos, restart timers."""
        await self._async_follow_storage_root()
        meters = self.data["meters"]
        if self.meter_id and (not meters or meters[-1]["meter_id"] != self.meter_id):
            meters.append({"meter_id": self.meter_id, "since": dt_util.now().isoformat()})
            await self._async_save()
        await self.hass.async_add_executor_job(self._make_folders)
        self._start_timers()
        self._async_updated()

    async def _async_follow_storage_root(self) -> dict[str, int] | None:
        """Move this house's photos when the photo folder option changed."""
        return await self._async_move_photos(str(self.storage_root))

    async def _async_move_photos(self, new: str) -> dict[str, int] | None:
        """Move this house's photos to the photo folder new; None if already there."""
        async with self._lock:
            old = self.data.get("storage_root")
            if old == new:
                return None
            self.data["storage_root"] = new
            result = None
            if old:
                old_house = Path(old) / ph.safe_component(self.house_id)
                moved, left = await self.hass.async_add_executor_job(
                    _move_tree, old_house, Path(new) / ph.safe_component(self.house_id)
                )
                result = {"moved": moved, "left": left}
                _LOGGER.info("Photos of %s moved from %s to %s: %s", self.name, old, new, result)
            await self._async_save()
        if result and result["left"]:
            await self.async_notify(
                "storage",
                "Gas meter: some photos were not moved",
                f"{self.name}: {result['left']} file(s) were left in {old} because a file"
                f" with the same name already exists in {new}.",
            )
        return result

    async def async_set_storage_dir(self, folder: str) -> dict[str, Any]:
        """Change the photo folder from the panel; the photos are moved along."""
        folder = str(Path(folder.strip())) if folder.strip() else ""
        error = await self.hass.async_add_executor_job(
            storage_dir_error, self.hass, folder, self.engine
        )
        if error:
            raise HomeAssistantError(_STORAGE_ERRORS[error])
        if folder == str(default_storage_dir(self.hass)):
            folder = ""  # follow the default
        new_root = Path(folder or default_storage_dir(self.hass))
        if await self.hass.async_add_executor_job(
            nested_house_folders, self.storage_root, new_root, self.house_root.name
        ):
            raise HomeAssistantError("Choose a folder that is not inside the current photo folder")
        # Move first: the options listener then finds the photos already there.
        result = await self._async_move_photos(str(new_root)) or {"moved": 0, "left": 0}
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, CONF_STORAGE_DIR: folder}
        )
        await self.hass.async_add_executor_job(self._make_folders)
        self._async_updated()
        return {**result, "storage_dir": str(self.house_root)}

    @callback
    def async_unload(self) -> None:
        """Stop timers."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []

    async def _async_save(self) -> None:
        await self._store.async_save(self.data)

    @callback
    def _async_updated(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_UPDATED.format(self.entry_id))

    # ------------------------------------------------------------------ queries

    def record(self, record_id: str) -> dict[str, Any]:
        """A record by id."""
        for rec in self.records:
            if rec["id"] == record_id:
                return rec
        raise HomeAssistantError(f"No reading with id {record_id}")

    @property
    def last_accepted(self) -> dict[str, Any] | None:
        """Latest accepted reading by photo time."""
        accepted = [r for r in self.records if r["status"] == STATUS_OK]
        return max(accepted, key=lambda r: r["taken_at"]) if accepted else None

    @property
    def last_photo(self) -> dict[str, Any] | None:
        """Latest photo that was not rejected, by photo time."""
        photos = [
            r for r in self.records if r.get("path") and r["status"] != STATUS_REJECTED
        ]
        return max(photos, key=lambda r: r["taken_at"]) if photos else None

    @property
    def latest_record(self) -> dict[str, Any] | None:
        """Most recently added record."""
        return self.records[-1] if self.records else None

    @property
    def pending(self) -> list[dict[str, Any]]:
        """Records waiting for a person to confirm or correct."""
        return [r for r in self.records if r["status"] in PENDING_STATUSES]

    def _previous_accepted(
        self, meter_id: str, before: str, exclude_id: str | None = None
    ) -> dict[str, Any] | None:
        candidates = [
            r
            for r in self.records
            if r["status"] == STATUS_OK
            and r["id"] != exclude_id
            and ph.normalize_meter_id(r.get("meter_id")) == meter_id
            and r["taken_at"] <= before
        ]
        return max(candidates, key=lambda r: r["taken_at"]) if candidates else None

    def abs_path(self, rec: dict[str, Any]) -> Path | None:
        """Absolute path of a record's photo."""
        return self.storage_root / rec["path"] if rec.get("path") else None

    def summary(self) -> dict[str, Any]:
        """State for the panel."""
        last = self.last_accepted
        return {
            "entry_id": self.entry_id,
            "name": self.name,
            "house_id": self.house_id,
            "meter_id": self.meter_id,
            "meters": self.data["meters"],
            "calibration": self.calibration,
            "engine": self.engine,
            "local": {
                **self.local.stats(),
                # Confirmed photos keep contradicting the learned digits.
                "fit_warning": self.engine == ENGINE_LOCAL
                and bool(self.data.get("fit_warning")),
                # The meter was replaced and the calibration is still the old meter's.
                "recalibrate": self.engine == ENGINE_LOCAL
                and self.local.reference is not None
                and (
                    not self.local.calibrated_for(self.meter_id)
                    or bool(self.data.get("recalibrate_required"))
                ),
            },
            "ai_task_entity": self.option(CONF_AI_TASK_ENTITY, None),
            "storage_dir": str(self.house_root),
            "readings": len(self.records),
            "storage_root": str(self.storage_root),
            "storage_custom": bool(self.option(CONF_STORAGE_DIR, "")),
            "media_dirs": dict(self.hass.config.media_dirs or {}),
            "inbox": str(self.inbox),
            "last_reading": last,
            "last_photo": self.last_photo,
            "pending": self.pending,
            "reminder": {
                "enabled": self.option(CONF_REMINDER_ENABLED, DEFAULT_REMINDER_ENABLED),
                "interval_days": self.option(
                    CONF_REMINDER_INTERVAL_DAYS, DEFAULT_REMINDER_INTERVAL_DAYS
                ),
                "time": self.option(CONF_REMINDER_TIME, DEFAULT_REMINDER_TIME),
                "next_due": self._next_due(),
            },
        }

    def history(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        """Newest records first; one page of them."""
        ordered = sorted(self.records, key=lambda r: r["taken_at"], reverse=True)
        return ordered[offset : offset + limit]

    # --------------------------------------------------------------- processing

    def _taken_at(self, exif_time: datetime | None) -> datetime:
        now = dt_util.now()
        if exif_time and self.option(CONF_USE_EXIF_TIME, DEFAULT_USE_EXIF_TIME):
            local = exif_time.replace(tzinfo=dt_util.get_default_time_zone())
            # A camera with a wrong clock must not file a photo years away.
            if now - timedelta(days=366) <= local <= now + timedelta(hours=1):
                return local
        return now

    async def async_process_photo(
        self, data: bytes, source: str, original_name: str | None = None
    ) -> dict[str, Any]:
        """Store a new photo, read it and record the result."""
        async with self._lock:
            try:
                loaded = await self.hass.async_add_executor_job(ph.load_photo, data)
            except Exception as err:
                raise HomeAssistantError(f"Not a readable image: {err}") from err
            taken_at = self._taken_at(loaded.exif_time)
            ocr = await self._async_ocr(loaded.image)
            rec: dict[str, Any] = {
                "id": uuid.uuid4().hex,
                "taken_at": taken_at.isoformat(),
                "uploaded_at": dt_util.now().isoformat(),
                "source": source,
                "original_name": original_name,
                "meter_id": self.meter_id,
                "detected_meter_id": ocr.meter_id if ocr else "",
                "value": ocr.value if ocr else None,
                "manual": False,
                "ocr": ocr.as_dict() if ocr else None,
            }
            self._judge(rec, ocr)
            if (
                rec["status"] == STATUS_METER_MISMATCH
                and rec["detected_meter_id"]
                and self.option(CONF_AUTO_SWITCH_METER, DEFAULT_AUTO_SWITCH_METER)
            ):
                await self._async_switch_meter(rec["detected_meter_id"])
                rec["meter_id"] = self.meter_id
                self._judge(rec, ocr)
                rec["reasons"].insert(0, "Meter id changed automatically")

            name_id = rec["detected_meter_id"] or self.meter_id
            final = await self.hass.async_add_executor_job(
                self._store_photo, loaded.image, taken_at, name_id
            )
            rec["path"] = final.relative_to(self.storage_root).as_posix()
            self.records.append(rec)
            await self._async_save()
            if rec["status"] == STATUS_OK:
                await self._async_after_accept(rec, loaded.image)
        self._async_updated()
        self._async_after_record(rec)
        return rec

    def _store_photo(self, image: Any, taken_at: datetime, meter_id: str) -> Path:
        folder = self.storage_root / ph.photo_relative_dir(self.house_id, taken_at)
        path = ph.unique_path(folder / ph.photo_filename(taken_at, meter_id))
        ph.write_bytes(path, ph.encode_jpeg(image, _STORED_PHOTO_MAX_SIDE, quality=92))
        return path

    def _judge(self, rec: dict[str, Any], ocr: OcrResult | None) -> None:
        if ocr is None:
            rec["status"] = STATUS_AWAITING_MANUAL
            rec["reasons"] = ["Enter the reading by hand"]
            return
        if ocr.needs_teaching:
            rec["status"] = STATUS_AWAITING_MANUAL
            rec["reasons"] = list(ocr.errors)
            return
        prev = self._previous_accepted(rec["meter_id"], rec["taken_at"], rec["id"])
        verdict = judge_reading(
            ocr,
            rec["meter_id"],
            prev["value"] if prev else None,
            datetime.fromisoformat(prev["taken_at"]) if prev else None,
            datetime.fromisoformat(rec["taken_at"]),
            float(
                self.option(CONF_MAX_DAILY_CONSUMPTION, DEFAULT_MAX_DAILY_CONSUMPTION)
            ),
        )
        rec["status"] = verdict.status
        rec["reasons"] = verdict.reasons

    def _prepare_attachments(self, image: Any) -> list[tuple[Path, str]]:
        """Write the images for the model; returns (path, description) pairs."""
        cal = self.calibration
        upright = ph.upright(image, cal)
        token = uuid.uuid4().hex[:8]
        out: list[tuple[Path, str]] = []
        regions = cal.get("regions") or {}
        if ph.valid_region(regions.get(REGION_READING)):
            path = self.work_dir / f"{token}_reading.jpg"
            ph.write_bytes(
                path,
                ph.encode_jpeg(
                    ph.crop_region(upright, regions[REGION_READING]), _CROP_MAX_SIDE
                ),
            )
            out.append((path, "A close-up of the counter digits (the reading)."))
        if ph.valid_region(regions.get(REGION_METER_ID)):
            path = self.work_dir / f"{token}_meter_id.jpg"
            ph.write_bytes(
                path,
                ph.encode_jpeg(
                    ph.crop_region(upright, regions[REGION_METER_ID]), _CROP_MAX_SIDE
                ),
            )
            out.append((path, "A close-up of the meter serial number (meter id)."))
        if len(out) < len(REGIONS):
            path = self.work_dir / f"{token}_full.jpg"
            ph.write_bytes(path, ph.encode_jpeg(upright, _FULL_PHOTO_MAX_SIDE))
            out.append(
                (path, "The whole meter, for anything the close-ups do not show.")
            )
        return out

    async def _async_ocr(self, image: Any) -> OcrResult | None:
        """Read the image with the chosen engine, or None in manual mode."""
        if self.engine == ENGINE_LOCAL:
            return await self._async_read_local(image)
        entity_id = self.option(CONF_AI_TASK_ENTITY, None)
        if self.engine == ENGINE_MANUAL or not entity_id:
            return None
        files: list[tuple[Path, str]] = []
        try:
            files = await self.hass.async_add_executor_job(
                self._prepare_attachments, image
            )
            attachments = []
            for path, description in files:
                media_id = media_source_id(self.hass, path)
                if media_id is None:
                    return OcrResult(
                        errors=[
                            f"Storage folder {self.storage_root} is not inside a media"
                            " folder, so the AI Task cannot see the photo"
                        ]
                    )
                attachments.append(Attachment(media_id, description))
            cal = self.calibration
            return await async_read_with_ai_task(
                self.hass,
                entity_id,
                attachments,
                cal.get("integer_digits") or None,
                int(cal.get("decimal_digits") or 0),
                str(cal.get("meter_id_hint") or ""),
                self.meter_id,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Reading the gas meter photo failed: %s", err)
            return OcrResult(errors=[str(err)])
        except Exception as err:
            _LOGGER.exception("Unexpected error reading the gas meter photo")
            return OcrResult(errors=[f"Unexpected error: {err}"])
        finally:
            if files:
                await self.hass.async_add_executor_job(
                    _unlink_all, [p for p, _ in files]
                )

    def _digit_counts(self) -> tuple[int, int] | None:
        cal = self.calibration
        if not cal.get("integer_digits"):
            return None
        return int(cal["integer_digits"]), int(cal.get("decimal_digits") or 0)

    async def _async_read_local(self, image: Any) -> OcrResult:
        """Read with the built-in reader; nothing leaves Home Assistant."""
        counts = self._digit_counts()
        if counts is None or self.local.reference is None:
            return OcrResult(
                errors=["Calibrate first: draw the reading region and set the digit counts"],
                needs_teaching=True,
            )
        try:
            res = await self.hass.async_add_executor_job(
                self.local.read, image, counts[0], counts[1], self.meter_id
            )
        except Exception as err:
            _LOGGER.exception("Local reading of the gas meter photo failed")
            return OcrResult(errors=[f"Unexpected error: {err}"])
        return OcrResult(
            value=res.value,
            raw_reading=res.raw,
            readable=res.confident,
            errors=res.errors,
            meter_changed=res.meter_changed,
            needs_teaching=res.value is None and not res.meter_changed,
            details={
                "engine": ENGINE_LOCAL,
                "alignment": res.alignment_score,
                "meter_similarity": res.meter_score,
                "digits": res.digits,
            },
        )

    async def _async_learn(
        self, rec: dict[str, Any], image: Any | None = None, corrected: list[int] | None = None
    ) -> None:
        """Teach the local reader the digits of an accepted photo."""
        counts = self._digit_counts()
        if (
            self.engine != ENGINE_LOCAL
            or counts is None
            or not self.local.calibrated_for(self.meter_id)
            or rec.get("meter_id") != self.meter_id
            or rec.get("value") is None
            or not rec.get("path")
        ):
            return
        try:
            if image is None:
                image = await self._async_load_image(rec)
            added = await self.hass.async_add_executor_job(
                partial(
                    self.local.learn,
                    image,
                    rec["value"],
                    counts[0],
                    counts[1],
                    corrected=corrected or (),
                )
            )
        except (OSError, ValueError, HomeAssistantError) as err:
            _LOGGER.warning("Could not learn from reading %s: %s", rec["id"], err)
            return
        _LOGGER.debug("Learned %s digit samples from %s", added, rec["id"])
        await self._async_track_fit(self.local.last_learn)

    async def _async_track_fit(self, outcome: str) -> None:
        """Warn when confirmed photos keep contradicting what was learned.

        Two conflicts in a row, on photos that line up well, almost always mean
        the reading box does not fit the drums or the digit count is wrong.
        """
        if outcome == "conflict":
            self.data["learn_conflicts"] = int(self.data.get("learn_conflicts") or 0) + 1
        elif outcome in ("learned", "nothing_new"):
            self.data["learn_conflicts"] = 0
        else:
            return
        warn = self.data["learn_conflicts"] >= FIT_CONFLICTS_TO_WARN
        if warn and not self.data.get("fit_warning"):
            self.data["fit_warning"] = True
            await self._async_save()
            await self.async_notify(
                "fit",
                "Gas meter: check the calibration",
                f"{self.name}: the built-in reader cannot learn from your confirmed readings."
                " The reading box probably does not fit the drums, or the number of digits"
                " is wrong. Open Calibrate, make the dividers fall between the drums and"
                " save: it then learns again from your confirmed photos.",
            )
        elif not warn and self.data.get("fit_warning") and outcome == "learned":
            self.data["fit_warning"] = False
            persistent_notification.async_dismiss(self.hass, self._notification_id("fit"))
        await self._async_save()

    async def _async_load_image(self, rec: dict[str, Any]) -> Any:
        path = self.abs_path(rec)
        if path is None:
            raise HomeAssistantError("This reading has no photo")
        data = await self.hass.async_add_executor_job(path.read_bytes)
        loaded = await self.hass.async_add_executor_job(ph.load_photo, data)
        return loaded.image

    async def async_reprocess(
        self, record_id: str, commit: bool
    ) -> dict[str, Any]:
        """Read a stored photo again with the current calibration."""
        rec = self.record(record_id)
        image = await self._async_load_image(rec)
        ocr = await self._async_ocr(image)
        if ocr is None:
            raise HomeAssistantError("Manual mode: choose a reading engine in the profile options")
        trial = {**rec, "meter_id": self.meter_id, "detected_meter_id": ocr.meter_id}
        trial["value"] = ocr.value
        self._judge(trial, ocr)
        if commit:
            async with self._lock:
                rec.update(
                    {
                        "meter_id": trial["meter_id"],
                        "detected_meter_id": ocr.meter_id,
                        "value": ocr.value,
                        "manual": False,
                        "ocr": ocr.as_dict(),
                        "status": trial["status"],
                        "reasons": trial["reasons"],
                    }
                )
                await self._async_save()
            self._async_updated()
            self._async_after_record(rec)
        return {**trial, "ocr": ocr.as_dict()}

    async def async_resolve(
        self,
        record_id: str,
        value: float | None = None,
        accept_meter_id: bool = False,
        reject: bool = False,
        new_meter_id: str | None = None,
        same_model: bool = True,
    ) -> dict[str, Any]:
        """A person confirms, corrects or rejects a reading.

        accept_meter_id takes the id read from the photo as the new meter;
        new_meter_id records a replacement with an id the person typed.
        same_model False means the new meter looks different: the learned
        digits are dropped and the built-in reader needs a new calibration.
        """
        switched = False
        energy_fix: str | None = None
        corrected: list[int] = []
        async with self._lock:
            rec = self.record(record_id)
            was_ok = rec["status"] == STATUS_OK
            old_value = rec.get("value")
            # When the old value became the sensor's state.
            saved_at = rec.get("resolved_at") or rec.get("uploaded_at") or rec["taken_at"]
            if reject:
                rec["status"] = STATUS_REJECTED
                rec["reasons"] = ["Rejected by user"]
            else:
                if accept_meter_id or new_meter_id:
                    meter = ph.normalize_meter_id(new_meter_id) or rec.get("detected_meter_id")
                    if not meter:
                        raise HomeAssistantError("Enter the id of the new meter")
                    await self._async_switch_meter(meter)
                    rec["meter_id"] = meter
                    switched = True
                if value is not None:
                    corrected = self._corrected_drums(rec, value)
                    rec["value"] = round(float(value), 6)
                    rec["manual"] = True
                if rec.get("value") is None:
                    raise HomeAssistantError("Enter the reading before confirming it")
                rec["status"] = STATUS_OK
                rec["reasons"] = ["Confirmed by user"]
            rec["resolved_at"] = dt_util.now().isoformat()
            if was_ok and old_value is not None:
                # A saved reading changed: the Energy statistics counted the old one.
                right = (
                    self._value_before(rec)
                    if rec["status"] == STATUS_REJECTED
                    else rec["value"]
                )
                if right is not None and abs(right - old_value) > 1e-9:
                    energy_fix = self._queue_energy_fix(old_value, right, saved_at)
            await self._async_save()
        if switched and not same_model:
            await self._async_mark_different_model()
        if rec["status"] == STATUS_OK and rec.get("path"):
            await self._async_after_accept(rec, None, switched and same_model, corrected)
        self._async_updated()
        self._async_after_record(rec)
        return {**rec, "energy_fix": energy_fix}

    async def async_delete_record(self, record_id: str, delete_photo: bool = True) -> dict[str, Any]:
        """Remove a reading from History, and its photo file unless told not to.

        A saved reading is first taken out of the sensor like a rejection: the
        sensor goes back to the reading before it and the Energy statistics are
        corrected. What the built-in reader learned from the photo is kept.
        """
        energy_fix: str | None = None
        async with self._lock:
            rec = self.record(record_id)
            if rec["status"] == STATUS_OK and rec.get("value") is not None:
                saved_at = rec.get("resolved_at") or rec.get("uploaded_at") or rec["taken_at"]
                right = self._value_before(rec)
                if right is not None and abs(right - rec["value"]) > 1e-9:
                    energy_fix = self._queue_energy_fix(rec["value"], right, saved_at)
            path = self.abs_path(rec) if delete_photo else None
            self.records.remove(rec)
            await self._async_save()
        photo_deleted = False
        if path is not None:
            photo_deleted = await self.hass.async_add_executor_job(
                _delete_photo, path, self.storage_root
            )
        self._async_updated()
        return {"deleted": record_id, "photo_deleted": photo_deleted, "energy_fix": energy_fix}

    async def async_usage(self) -> dict[str, Any]:
        """How many readings and photos there are and how much space they take."""
        photos, size = await self.hass.async_add_executor_job(_folder_usage, self.house_root)
        return {
            "readings": len(self.records),
            "photos": photos,
            "photo_bytes": size,
            "data_bytes": len(json.dumps(self.data, default=str)),
            "storage_dir": str(self.house_root),
        }

    def _corrected_drums(self, rec: dict[str, Any], value: float) -> list[int]:
        """Drums where a person's value differs from what the reader read.

        At most MAX_CORRECTED_DRUMS: a reading that differs in more drums is
        more likely a typo or a different photo than a misread drum.
        """
        counts = self._digit_counts()
        raw = str((rec.get("ocr") or {}).get("raw_reading") or "")
        if counts is None or not raw.isdigit():
            return []
        try:
            labels = "".join(str(d) for d in digit_labels(float(value), *counts))
        except ValueError:
            return []
        if len(raw) != len(labels):
            return []
        diff = [i for i, (a, b) in enumerate(zip(raw, labels, strict=True)) if a != b]
        return diff if len(diff) <= MAX_CORRECTED_DRUMS else []

    def _value_before(self, rec: dict[str, Any]) -> float | None:
        """The accepted reading just before this one, by photo time."""
        earlier = [
            r
            for r in self.records
            if r is not rec
            and r["status"] == STATUS_OK
            and r.get("value") is not None
            and r["taken_at"] < rec["taken_at"]
        ]
        return max(earlier, key=lambda r: r["taken_at"])["value"] if earlier else None

    def _reading_entity_id(self) -> str | None:
        return er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, f"{self.entry_id}_reading"
        )

    def _queue_energy_fix(self, wrong: float, right: float, saved_at: str) -> str:
        """Remember to correct the statistics; returns what the person is told."""
        entity_id = self._reading_entity_id()
        if entity_id is None:
            return "none"
        if "recorder" not in self.hass.config.components:
            return "unavailable"
        self.data["energy_fixes"].append(
            {
                "id": uuid.uuid4().hex,
                "entity_id": entity_id,
                "wrong": wrong,
                "right": right,
                "since": saved_at,
                "created": dt_util.utcnow().isoformat(),
            }
        )
        return "scheduled"

    async def _async_energy_tick(self, _now: datetime | None = None) -> None:
        """Apply the statistics fixes whose period has been compiled."""
        fixes = list(self.data.get("energy_fixes") or [])
        if not fixes or "recorder" not in self.hass.config.components:
            return
        from homeassistant.components.recorder import (  # noqa: PLC0415
            get_instance,
            history,
        )

        instance = get_instance(self.hass)
        now = dt_util.utcnow()
        done: set[str] = set()
        for fix in fixes:
            since = dt_util.parse_datetime(fix["since"])
            created = dt_util.parse_datetime(fix["created"]) or now
            if since is None:
                done.add(fix["id"])
                continue
            since = dt_util.as_utc(since)
            try:
                states = await instance.async_add_executor_job(
                    partial(
                        history.state_changes_during_period,
                        self.hass,
                        since - timedelta(minutes=10),
                        now,
                        fix["entity_id"],
                        no_attributes=True,
                        include_start_time_state=True,
                    )
                )
            except Exception:  # noqa: BLE001 - retried at the next tick
                _LOGGER.exception("Could not read the history of %s", fix["entity_id"])
                continue
            changes = [
                (state.last_changed, _number(state.state))
                for state in states.get(fix["entity_id"], [])
            ]
            outcome = energy.plan_fix(changes, fix["wrong"], fix["right"], since)
            if outcome == "wait":
                if now - created > energy.GIVE_UP_AFTER:
                    done.add(fix["id"])
                continue
            if isinstance(outcome, energy.FixPlan):
                if now < outcome.due:
                    continue
                unit = UnitOfVolume.CUBIC_METERS
                instance.async_adjust_statistics(fix["entity_id"], outcome.start, outcome.adjust, unit)
                instance.async_adjust_statistics(fix["entity_id"], outcome.end, -outcome.adjust, unit)
                _LOGGER.info(
                    "Energy statistics of %s corrected by %+.3f m³ from %s to %s",
                    fix["entity_id"], outcome.adjust, outcome.start, outcome.end,
                )
            elif outcome == "reset":
                await self.async_notify(
                    "energy",
                    "Gas meter: check the Energy statistics",
                    f"{self.name}: a corrected reading ({fix['wrong']} → {fix['right']} m³)"
                    " changed by more than 10%, which Home Assistant counts as a meter reset."
                    " Fix the gas statistics by hand in Developer tools → Statistics.",
                )
            done.add(fix["id"])
        if done:
            self.data["energy_fixes"] = [
                f for f in self.data["energy_fixes"] if f["id"] not in done
            ]
            await self._async_save()

    async def async_add_manual_reading(
        self, value: float, taken_at: datetime | None = None
    ) -> dict[str, Any]:
        """Record a reading typed by a person, without a photo."""
        when = dt_util.as_local(taken_at) if taken_at else dt_util.now()
        rec = {
            "id": uuid.uuid4().hex,
            "taken_at": when.isoformat(),
            "uploaded_at": dt_util.now().isoformat(),
            "source": "manual",
            "original_name": None,
            "meter_id": self.meter_id,
            "detected_meter_id": "",
            "value": round(float(value), 6),
            "manual": True,
            "ocr": None,
            "path": None,
            "status": STATUS_OK,
            "reasons": ["Entered by user"],
        }
        async with self._lock:
            self.records.append(rec)
            await self._async_save()
        self._async_updated()
        self._async_after_record(rec)
        return rec

    async def async_set_meter_id(self, meter_id: str, same_model: bool = True) -> None:
        """Change the installed meter (the meter was replaced).

        With a different model the learned digits are dropped. Either way the
        built-in reader checks the next photo of the new meter: if it lines up
        with the calibration, the calibration is kept, otherwise the panel asks
        for a new one.
        """
        await self._async_switch_meter(meter_id)
        if not same_model:
            await self._async_mark_different_model()
        self._async_updated()

    async def _async_mark_different_model(self) -> None:
        """A different-looking meter: forget its digits, wait for a new calibration.

        Until then nothing is adopted automatically: another model can line up
        with the old calibration well enough to fool the alignment.
        """
        await self.hass.async_add_executor_job(self.local.forget_digits)
        self.data["recalibrate_required"] = True
        await self._async_save()

    async def async_keep_calibration(self) -> None:
        """The new meter sits where the old one was: keep the calibration."""
        await self.hass.async_add_executor_job(self.local.adopt_meter, self.meter_id)
        self.data["recalibrate_required"] = False
        await self._async_save()
        self._async_updated()

    async def _async_after_accept(
        self,
        rec: dict[str, Any],
        image: Any | None,
        new_meter: bool = False,
        corrected: list[int] | None = None,
    ) -> None:
        """After a photo reading is accepted: adopt a new meter, then learn."""
        if self.engine != ENGINE_LOCAL or self.local.reference is None or not rec.get("path"):
            return
        if rec.get("meter_id") != self.meter_id:
            return  # an old photo of a previous meter
        try:
            if image is None:
                image = await self._async_load_image(rec)
        except (OSError, HomeAssistantError) as err:
            _LOGGER.warning("Could not open photo of reading %s: %s", rec["id"], err)
            return
        if self.data.get("recalibrate_required"):
            return  # learned after the new calibration, which re-learns these photos
        if new_meter or not self.local.calibrated_for(self.meter_id):
            counts = self._digit_counts() or (0, 0)
            adopted = await self.hass.async_add_executor_job(
                self.local.set_meter_reference,
                image,
                self.meter_id,
                rec.get("value"),
                counts[0],
                counts[1],
            )
            if not adopted:
                _LOGGER.info(
                    "Photo of meter %s does not line up with the calibration;"
                    " recalibrate on it", self.meter_id
                )
        if self.local.calibrated_for(self.meter_id):
            await self._async_learn(rec, image, corrected)

    async def _async_switch_meter(self, meter_id: str) -> None:
        new_id = ph.normalize_meter_id(meter_id)
        if not new_id:
            raise HomeAssistantError("Meter id is empty")
        if new_id == self.meter_id:
            return
        # Updating options fires the update listener, which records the change.
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, CONF_METER_ID: new_id}
        )
        meters = self.data["meters"]
        if not meters or meters[-1]["meter_id"] != new_id:
            meters.append({"meter_id": new_id, "since": dt_util.now().isoformat()})
            await self._async_save()

    async def async_save_calibration(
        self, calibration: dict[str, Any], record_id: str | None = None
    ) -> None:
        """Store new rotation, regions and digit counts.

        The photo the regions were drawn on (record_id, else the last photo)
        becomes the local reader's reference for aligning new photos.
        """
        merged = copy.deepcopy(self.calibration)
        for key in ("rotation", "tilt", "integer_digits", "decimal_digits", "meter_id_hint"):
            if key in calibration:
                merged[key] = calibration[key]
        for region in REGIONS:
            if region in (calibration.get("regions") or {}):
                value = calibration["regions"][region]
                if value is not None and not ph.valid_region(value):
                    raise HomeAssistantError(f"Region {region} is outside the photo")
                merged["regions"][region] = value
        if ph.valid_region(merged["regions"].get(REGION_READING)):
            local = self.engine == ENGINE_LOCAL
            rec = self.record(record_id) if record_id else self.last_photo
            if local and (rec is None or not rec.get("path")):
                raise HomeAssistantError("Upload a photo first")
            if local and not merged.get("integer_digits"):
                raise HomeAssistantError("Set the number of whole-number digits")
            if rec is not None and rec.get("path"):
                # Kept for every engine, so switching to the built-in one later works.
                image = await self._async_load_image(rec)
                try:
                    await self.hass.async_add_executor_job(
                        self.local.set_reference, image, merged, self.meter_id
                    )
                except ValueError as err:
                    raise HomeAssistantError(str(err)) from err
        self.data["calibration"] = merged
        if self.data.get("fit_warning"):
            # Digits learned through badly fitting boxes are junk: start again;
            # the re-learning below teaches it from the confirmed photos.
            await self.hass.async_add_executor_job(self.local.forget_digits)
        self._clear_fit_warning()
        if self.local.calibrated_for(self.meter_id):
            self.data["recalibrate_required"] = False
        await self._async_save()
        self._async_updated()
        if self.engine == ENGINE_LOCAL and self.local.reference is not None:
            # Past confirmed photos teach the reader right away.
            self.entry.async_create_background_task(
                self.hass, self.async_relearn(), f"{DOMAIN}_relearn"
            )

    async def async_forget_digits(self) -> None:
        """Drop everything the local reader learned."""
        await self.hass.async_add_executor_job(self.local.forget_digits)
        self._clear_fit_warning()
        await self._async_save()
        self._async_updated()

    def _clear_fit_warning(self) -> None:
        self.data["learn_conflicts"] = 0
        self.data["fit_warning"] = False
        persistent_notification.async_dismiss(self.hass, self._notification_id("fit"))

    async def async_relearn(self) -> int:
        """Learn again from the current meter's accepted photos (after a new calibration)."""
        count = 0
        for rec in list(self.records):
            if rec["status"] == STATUS_OK and rec.get("path") and rec.get("meter_id") == self.meter_id:
                await self._async_learn(rec)
                count += 1
        self._async_updated()
        return count

    async def async_calibration_image(
        self, record_id: str | None, rotation: int | None, tilt: float | None = None
    ) -> bytes:
        """Photo used to draw regions, rotated and levelled as the calibration says."""
        rec = self.record(record_id) if record_id else self.last_photo
        path = self.abs_path(rec) if rec else None
        if path is None:
            raise HomeAssistantError("Upload a photo first")
        rot = self.calibration.get("rotation", 0) if rotation is None else rotation
        lvl = self.calibration.get("tilt") if tilt is None else tilt

        def _render() -> bytes:
            loaded = ph.load_photo(path.read_bytes())
            img = ph.upright(loaded.image, {"rotation": rot, "tilt": lvl})
            return ph.encode_jpeg(img, _FULL_PHOTO_MAX_SIDE)

        return await self.hass.async_add_executor_job(_render)

    async def async_level(
        self,
        record_id: str | None,
        rotation: int,
        from_tilt: float,
        to_tilt: float | None,
        regions: dict[str, Any],
    ) -> dict[str, Any]:
        """Change the tilt of the calibration photo, or find it (to_tilt None).

        Returns the new tilt and the regions moved so they stay on the same
        spot of the meter. Nothing is saved: the page saves the calibration.
        """
        rec = self.record(record_id) if record_id else self.last_photo
        path = self.abs_path(rec) if rec else None
        if path is None:
            raise HomeAssistantError("Upload a photo first")

        def _work() -> dict[str, Any]:
            image = ph.rotate(ph.load_photo(path.read_bytes()).image, rotation)
            target = to_tilt
            if target is None:
                target = ph.estimate_tilt(
                    image, 0, from_tilt, regions.get(REGION_READING)
                )
            target = max(-15.0, min(15.0, float(target)))
            moved = {
                key: ph.map_region(regions.get(key), image.size, from_tilt, target)
                for key in REGIONS
            }
            return {"tilt": target, "regions": moved}

        return await self.hass.async_add_executor_job(_work)

    # ------------------------------------------------------------ notifications

    def _notification_id(self, tag: str) -> str:
        return f"{DOMAIN}_{self.entry_id}_{tag}"

    async def async_notify(self, tag: str, title: str, message: str) -> None:
        """Send a message to the persistent notifications and notify services."""
        if self.option(CONF_PERSISTENT_NOTIFICATION, DEFAULT_PERSISTENT_NOTIFICATION):
            persistent_notification.async_create(
                self.hass,
                f"{message}\n\n[Open the gas meter page](/{PANEL_URL})",
                title,
                self._notification_id(tag),
            )
        for service in self.option(CONF_NOTIFY_SERVICES, []) or []:
            name = str(service).removeprefix("notify.")
            if not self.hass.services.has_service("notify", name):
                _LOGGER.warning("Notify service notify.%s does not exist", name)
                continue
            try:
                await self.hass.services.async_call(
                    "notify",
                    name,
                    {
                        "title": title,
                        "message": message,
                        "data": {
                            "url": f"/{PANEL_URL}",
                            "clickAction": f"/{PANEL_URL}",
                            "tag": self._notification_id(tag),
                        },
                    },
                    blocking=True,
                )
            except HomeAssistantError as err:
                _LOGGER.warning("Sending the reminder with notify.%s failed: %s", name, err)

    @callback
    def _async_after_record(self, rec: dict[str, Any]) -> None:
        """Clear or raise notifications after a record changes."""
        if rec["status"] != STATUS_REJECTED and rec.get("path"):
            persistent_notification.async_dismiss(
                self.hass, self._notification_id("reminder")
            )
        if not self.pending:
            persistent_notification.async_dismiss(
                self.hass, self._notification_id("review")
            )
            return
        if rec["status"] in PENDING_STATUSES:
            reasons = "; ".join(rec.get("reasons") or [])
            titles = {
                STATUS_METER_MISMATCH: "Gas meter id changed?",
                STATUS_OCR_FAILED: "Gas meter photo could not be read",
                STATUS_AWAITING_MANUAL: "Enter the gas meter reading",
            }
            self.hass.async_create_task(
                self.async_notify(
                    "review",
                    titles.get(rec["status"], "Check the gas meter reading"),
                    f"{self.name}: {reasons}",
                )
            )

    def _last_photo_time(self) -> datetime | None:
        last = self.last_photo
        return datetime.fromisoformat(last["taken_at"]) if last else None

    def _next_due(self) -> str | None:
        last = self._last_photo_time()
        if last is None:
            return None
        days = int(self.option(CONF_REMINDER_INTERVAL_DAYS, DEFAULT_REMINDER_INTERVAL_DAYS))
        return (last + timedelta(days=days)).isoformat()

    def reminder_due(self, now: datetime) -> bool:
        """Whether a reminder should go out now."""
        if not self.option(CONF_REMINDER_ENABLED, DEFAULT_REMINDER_ENABLED):
            return False
        interval = int(
            self.option(CONF_REMINDER_INTERVAL_DAYS, DEFAULT_REMINDER_INTERVAL_DAYS)
        )
        repeat = int(self.option(CONF_REMINDER_REPEAT_DAYS, DEFAULT_REMINDER_REPEAT_DAYS))
        last = self._last_photo_time()
        # Compare a little early so a photo taken at 19:00:05 counts at 19:00.
        slack = timedelta(hours=1)
        if last is not None and now - last < timedelta(days=interval) - slack:
            return False
        sent = self.data.get("last_reminder")
        if sent and now - datetime.fromisoformat(sent) < timedelta(days=repeat) - slack:
            return False
        return True

    async def _async_reminder_tick(self, now: datetime) -> None:
        if self.reminder_due(dt_util.as_local(now)):
            await self.async_send_reminder()

    async def async_send_reminder(self) -> None:
        """Ask for a new photo of the meter."""
        last = self._last_photo_time()
        since = f"Last photo: {last.strftime('%Y-%m-%d')}." if last else "No photo yet."
        await self.async_notify(
            "reminder",
            "Time to photograph the gas meter",
            f"{self.name} (meter {self.meter_id or '?'}). {since}"
            " Open the gas meter page and upload a photo.",
        )
        self.data["last_reminder"] = dt_util.now().isoformat()
        await self._async_save()

    # -------------------------------------------------------------------- inbox

    async def _async_scan_inbox(self, _now: datetime | None = None) -> None:
        if self._inbox_busy:
            return
        self._inbox_busy = True
        try:
            files = await self.hass.async_add_executor_job(self._inbox_files)
            for path in files:
                await self._async_process_inbox_file(path)
        finally:
            self._inbox_busy = False

    def _inbox_files(self) -> list[Path]:
        if not self.inbox.is_dir():
            return []
        cutoff = time.time() - 5  # skip files still being written
        return sorted(
            p
            for p in self.inbox.iterdir()
            if p.is_file()
            and p.suffix.lower() in ALLOWED_EXTENSIONS
            and p.stat().st_mtime < cutoff
        )

    async def _async_process_inbox_file(self, path: Path) -> None:
        try:
            data = await self.hass.async_add_executor_job(path.read_bytes)
            await self.async_process_photo(data, "inbox", path.name)
        except Exception as err:  # noqa: BLE001 - one bad file must not stop the scan
            _LOGGER.warning("Could not process %s: %s", path, err)
            await self.hass.async_add_executor_job(_move_to_failed, path)
            return
        await self.hass.async_add_executor_job(_unlink_all, [path])


def _unlink_all(paths: list[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def _move_to_failed(path: Path) -> None:
    failed = path.parent / "failed"
    failed.mkdir(exist_ok=True)
    shutil.move(str(path), str(ph.unique_path(failed / path.name)))


def get_profile(hass: HomeAssistant, entry_id: str) -> GasMeterProfile:
    """The loaded profile of a config entry, or raise."""
    entry = hass.config_entries.async_get_entry(entry_id)
    profile = getattr(entry, "runtime_data", None) if entry else None
    if entry is None or entry.domain != DOMAIN or not isinstance(profile, GasMeterProfile):
        raise ServiceValidationError(f"No loaded gas meter profile {entry_id}")
    return profile


def loaded_profiles(hass: HomeAssistant) -> list[GasMeterProfile]:
    """All loaded profiles."""
    return [
        entry.runtime_data
        for entry in hass.config_entries.async_loaded_entries(DOMAIN)
        if isinstance(getattr(entry, "runtime_data", None), GasMeterProfile)
    ]


def _number(state: str) -> float | None:
    try:
        return float(state)
    except (TypeError, ValueError):
        return None
