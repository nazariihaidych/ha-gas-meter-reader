"""Authenticated HTTP views: photo upload and photo download for the panel."""

from __future__ import annotations

from http import HTTPStatus
import logging
import math

from aiohttp import BodyPartReader, web

from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import ALLOWED_EXTENSIONS, DOMAIN
from .manager import get_profile

_LOGGER = logging.getLogger(__name__)

_MAX_UPLOAD_BYTES = 15 * 1024 * 1024


def async_register_views(hass: HomeAssistant) -> None:
    """Register the views."""
    hass.http.register_view(UploadView())
    hass.http.register_view(PhotoView())
    hass.http.register_view(CalibrationImageView())


class UploadView(HomeAssistantView):
    """Receive a meter photo as multipart form field 'file'."""

    url = f"/api/{DOMAIN}/upload/{{entry_id}}"
    name = f"api:{DOMAIN}:upload"

    async def post(self, request: web.Request, entry_id: str) -> web.Response:
        """Store and read the uploaded photo."""
        hass = request.app[KEY_HASS]
        try:
            profile = get_profile(hass, entry_id)
        except HomeAssistantError as err:
            return self.json_message(str(err), HTTPStatus.NOT_FOUND)

        reader = await request.multipart()
        field = await reader.next()
        while field is not None and getattr(field, "name", None) != "file":
            field = await reader.next()
        if field is None or not isinstance(field, BodyPartReader):
            return self.json_message("Send the photo in a 'file' field", HTTPStatus.BAD_REQUEST)

        filename = field.filename or "upload.jpg"
        suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if suffix and suffix not in ALLOWED_EXTENSIONS:
            return self.json_message(
                f"Unsupported file type {suffix}; use JPEG, PNG or WebP",
                HTTPStatus.BAD_REQUEST,
            )
        data = bytearray()
        while chunk := await field.read_chunk():
            data.extend(chunk)
            if len(data) > _MAX_UPLOAD_BYTES:
                return self.json_message("Photo is too large", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)

        try:
            record = await profile.async_process_photo(bytes(data), "upload", filename)
        except HomeAssistantError as err:
            return self.json_message(str(err), HTTPStatus.BAD_REQUEST)
        return self.json(record)


class PhotoView(HomeAssistantView):
    """Serve a stored photo of a reading."""

    url = f"/api/{DOMAIN}/photo/{{entry_id}}/{{record_id}}"
    name = f"api:{DOMAIN}:photo"

    async def get(self, request: web.Request, entry_id: str, record_id: str) -> web.StreamResponse:
        """Return the photo file."""
        hass = request.app[KEY_HASS]
        try:
            profile = get_profile(hass, entry_id)
            path = profile.abs_path(profile.record(record_id))
        except HomeAssistantError as err:
            return self.json_message(str(err), HTTPStatus.NOT_FOUND)
        if path is None or not await hass.async_add_executor_job(path.is_file):
            return self.json_message("Photo not found", HTTPStatus.NOT_FOUND)
        return web.FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})


class CalibrationImageView(HomeAssistantView):
    """Serve a photo rotated as the calibration would see it."""

    url = f"/api/{DOMAIN}/calibration_image/{{entry_id}}"
    name = f"api:{DOMAIN}:calibration_image"

    async def get(self, request: web.Request, entry_id: str) -> web.Response:
        """Return a JPEG."""
        hass = request.app[KEY_HASS]
        record_id = request.query.get("record_id") or None
        try:
            rotation = int(request.query["rotation"]) if "rotation" in request.query else None
            tilt = float(request.query["tilt"]) if request.query.get("tilt") else None
            if tilt is not None and not (math.isfinite(tilt) and -15 <= tilt <= 15):
                raise ValueError("tilt out of range")
        except ValueError:
            return self.json_message("rotation must be a number and tilt between -15 and 15", HTTPStatus.BAD_REQUEST)
        try:
            profile = get_profile(hass, entry_id)
            data = await profile.async_calibration_image(record_id, rotation, tilt)
        except HomeAssistantError as err:
            return self.json_message(str(err), HTTPStatus.NOT_FOUND)
        return web.Response(body=data, content_type="image/jpeg", headers={"Cache-Control": "no-store"})
