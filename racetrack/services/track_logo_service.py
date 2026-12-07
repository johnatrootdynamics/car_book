from io import BytesIO

from boto3.exceptions import S3UploadFailedError
from botocore.exceptions import BotoCoreError, ClientError
from flask import current_app
from PIL import Image, ImageOps
from werkzeug.datastructures import FileStorage

from .storage_service import upload_public_image


LOGO_MAX_BYTES = 8 * 1024 * 1024
LOGO_MAX_PIXELS = 16_000_000
LOGO_MAX_SIZE = (512, 512)


class InvalidTrackLogo(ValueError):
    pass


class TrackLogoStorageError(RuntimeError):
    pass


def store_track_logo(track_id, upload):
    if not upload or not upload.filename:
        raise InvalidTrackLogo("Choose a PNG, JPEG, or WebP logo.")
    raw = upload.stream.read(LOGO_MAX_BYTES + 1)
    if len(raw) > LOGO_MAX_BYTES:
        raise InvalidTrackLogo("Choose a logo that is 8 MB or smaller.")

    output = BytesIO()
    try:
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as source:
            if source.width * source.height > LOGO_MAX_PIXELS:
                raise InvalidTrackLogo("Choose a logo with 16 megapixels or fewer.")
            logo = ImageOps.exif_transpose(source).convert("RGBA")
            logo.thumbnail(LOGO_MAX_SIZE, Image.Resampling.LANCZOS)
            logo.info.clear()
            logo.save(output, format="PNG")
    except InvalidTrackLogo:
        raise
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise InvalidTrackLogo("That file could not be read as a PNG, JPEG, or WebP image.") from error

    try:
        return upload_public_image(
            FileStorage(stream=output, filename="logo.png", content_type="image/png"),
            bucket=current_app.config["S3_BUCKET"],
            endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
            access_key=current_app.config["S3_ACCESS_KEY"],
            secret_key=current_app.config["S3_SECRET_KEY"],
            key_prefix=f"tracks/{track_id}/logo",
        )
    except (BotoCoreError, ClientError, S3UploadFailedError) as error:
        current_app.logger.exception("Could not store logo for track %s", track_id)
        raise TrackLogoStorageError("The logo could not be uploaded. Try again.") from error
