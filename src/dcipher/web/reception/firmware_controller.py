"""Controller: the board downloads its firmware."""

from http import HTTPStatus

from ...application.ports.firmware_repository import FirmwareRepository
from ...domain.board.firmware_image import FirmwareImage
from ..http.http_error import HttpError
from ..http.request import Request
from ..http.response import BINARY_TYPE, Response


class FirmwareController:
    """Serves the published image: `GET /api/firmware` describes it, `GET /api/firmware/image` sends it."""

    def __init__(self, firmware: FirmwareRepository) -> None:
        self._firmware = firmware

    def manifest(self, request: Request) -> Response:
        """Version, size and hash of the image, as text only: the board's form (`tripota.h`)."""
        if request.arg("format", "") != "text":
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: text")
        image = self._published()
        return Response.text(image.manifest, image.etag, {"Cache-Control": "no-store"})

    def image(self, _: Request) -> Response:
        """The image itself."""
        image = self._published()
        return Response(image.data, content_type=BINARY_TYPE, etag=image.etag, headers={"Cache-Control": "no-store"})

    def _published(self) -> FirmwareImage:
        image, error = self._firmware.current()
        if error:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, error)
        if image is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "no firmware image published")
        return image
