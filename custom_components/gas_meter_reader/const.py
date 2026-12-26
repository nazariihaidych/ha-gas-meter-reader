"""Constants for the Gas Meter Reader integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "gas_meter_reader"
NAME: Final = "Gas Meter Reader"

# Config entry data
CONF_HOUSE_ID: Final = "house_id"
CONF_METER_ID: Final = "meter_id"
CONF_PROFILE_NAME: Final = "profile_name"

# Options
CONF_ENGINE: Final = "engine"
CONF_AI_TASK_ENTITY: Final = "ai_task_entity"
CONF_STORAGE_DIR: Final = "storage_dir"
CONF_USE_EXIF_TIME: Final = "use_exif_time"
CONF_AUTO_SWITCH_METER: Final = "auto_switch_meter"
CONF_MAX_DAILY_CONSUMPTION: Final = "max_daily_consumption"
CONF_REMINDER_ENABLED: Final = "reminder_enabled"
CONF_REMINDER_INTERVAL_DAYS: Final = "reminder_interval_days"
CONF_REMINDER_TIME: Final = "reminder_time"
CONF_REMINDER_REPEAT_DAYS: Final = "reminder_repeat_days"
CONF_NOTIFY_SERVICES: Final = "notify_services"
CONF_PERSISTENT_NOTIFICATION: Final = "persistent_notification"

ENGINE_LOCAL: Final = "local"
ENGINE_AI_TASK: Final = "ai_task"
ENGINE_MANUAL: Final = "manual"
ENGINES: Final = [ENGINE_LOCAL, ENGINE_AI_TASK, ENGINE_MANUAL]

DEFAULT_USE_EXIF_TIME: Final = True
DEFAULT_AUTO_SWITCH_METER: Final = False
DEFAULT_MAX_DAILY_CONSUMPTION: Final = 50.0  # m³ per day
DEFAULT_REMINDER_ENABLED: Final = True
DEFAULT_REMINDER_INTERVAL_DAYS: Final = 30
DEFAULT_REMINDER_TIME: Final = "19:00:00"
DEFAULT_REMINDER_REPEAT_DAYS: Final = 1
DEFAULT_PERSISTENT_NOTIFICATION: Final = True

STORAGE_SUBDIR: Final = "gas_meter_reader"
INBOX_DIR: Final = "inbox"
WORK_DIR: Final = ".work"
MODEL_DIR: Final = "gas_meter_reader"  # under <config>/.storage, never in media
INBOX_SCAN_INTERVAL_SECONDS: Final = 60

STORE_VERSION: Final = 1
# Confirmed photos in a row the built-in reader could not learn from before it
# warns that the calibration boxes probably do not fit the drums.
FIT_CONFLICTS_TO_WARN: Final = 2
MAX_RECORDS: Final = 2000

PANEL_URL: Final = "gas-meter-reader"
PANEL_TITLE: Final = "Gas meter"
PANEL_ICON: Final = "mdi:meter-gas"
PANEL_COMPONENT: Final = "gas-meter-reader-panel"
STATIC_URL: Final = "/gas_meter_reader_static"

SIGNAL_UPDATED: Final = f"{DOMAIN}_updated_{{}}"

# Record statuses
STATUS_OK: Final = "ok"
STATUS_NEEDS_REVIEW: Final = "needs_review"
STATUS_METER_MISMATCH: Final = "meter_mismatch"
STATUS_OCR_FAILED: Final = "ocr_failed"
STATUS_AWAITING_MANUAL: Final = "awaiting_manual"
STATUS_REJECTED: Final = "rejected"
STATUSES: Final = [
    STATUS_OK,
    STATUS_NEEDS_REVIEW,
    STATUS_METER_MISMATCH,
    STATUS_OCR_FAILED,
    STATUS_AWAITING_MANUAL,
    STATUS_REJECTED,
]
PENDING_STATUSES: Final = {
    STATUS_NEEDS_REVIEW,
    STATUS_METER_MISMATCH,
    STATUS_OCR_FAILED,
    STATUS_AWAITING_MANUAL,
}

REGION_READING: Final = "reading"
REGION_METER_ID: Final = "meter_id"
REGIONS: Final = (REGION_READING, REGION_METER_ID)

DEFAULT_CALIBRATION: Final = {
    "rotation": 0,
    "tilt": None,  # degrees; None until straightened (automatically or by hand)
    "regions": {REGION_READING: None, REGION_METER_ID: None},
    "integer_digits": None,
    "decimal_digits": 3,
    "meter_id_hint": "",
}

ALLOWED_EXTENSIONS: Final = {".jpg", ".jpeg", ".png", ".webp"}
