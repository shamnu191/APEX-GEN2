from __future__ import annotations

import io
import secrets
import warnings
from pathlib import Path

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.datastructures import FileStorage

from SIERRA_HEALTHCARE.app.modules.items.services import ItemValidationError

PRODUCT_IMAGE_PREFIX = "product_images/"
ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
ALLOWED_DECODED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_SOURCE_IMAGE_BYTES = 12 * 1024 * 1024
MAX_IMAGE_DIMENSION = 1200
MIN_IMAGE_DIMENSION = 384
MAX_FINAL_IMAGE_BYTES = 500 * 1024

# Ordered from least destructive to more aggressive.  Small source images are
# never upscaled: duplicate dimensions are skipped automatically.
_OPTIMIZATION_PLAN: tuple[tuple[int, int | None], ...] = (
    (1200, None),
    (1100, None),
    (1000, None),
    (900, None),
    (1200, 256),
    (1100, 256),
    (1000, 256),
    (900, 256),
    (800, 256),
    (1000, 192),
    (900, 192),
    (800, 192),
    (700, 192),
    (900, 128),
    (800, 128),
    (700, 128),
    (600, 128),
    (800, 96),
    (700, 96),
    (600, 96),
    (512, 96),
    (700, 64),
    (600, 64),
    (512, 64),
    (448, 64),
    (MIN_IMAGE_DIMENSION, 64),
)


def _spaces_enabled() -> bool:
    return bool(str(current_app.config.get("SPACES_BUCKET") or "").strip())


def _spaces_client():
    client = current_app.extensions.get("apex_product_image_spaces_client")
    if client is None:
        # Keep local development independent of optional object-storage imports.
        import boto3
        from botocore.config import Config as BotoConfig
        region = current_app.config["SPACES_REGION"]
        endpoint = str(current_app.config.get("SPACES_ENDPOINT_URL") or "").strip().rstrip("/")
        client = boto3.client(
            "s3",
            region_name=region,
            endpoint_url=endpoint or f"https://{region}.digitaloceanspaces.com",
            aws_access_key_id=current_app.config["SPACES_ACCESS_KEY_ID"],
            aws_secret_access_key=current_app.config["SPACES_SECRET_ACCESS_KEY"],
            config=BotoConfig(signature_version="s3v4", connect_timeout=5, read_timeout=15,
                              retries={"max_attempts": 2, "mode": "standard"}),
        )
        current_app.extensions["apex_product_image_spaces_client"] = client
    return client


def _spaces_object_key(reference: str) -> str:
    key = image_key(reference)
    if not key:
        raise ItemValidationError("Invalid Product Image reference.")
    from SIERRA_HEALTHCARE.app.independent.database import target
    # Keep existing Healthcare keys unchanged. Life can never resolve them,
    # including when it has the same bucket and relative database reference.
    own_namespace = "sierra_life/" if target() == "life" else ""
    prefix = str(current_app.config.get("SPACES_PREFIX") or "").strip().strip("/")
    object_key = f"{own_namespace}product_images/{key}"
    return f"{prefix}/{object_key}" if prefix else object_key


def _image_mimetype(reference: str) -> str:
    return {".png": "image/png", ".webp": "image/webp",
            ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(
        Path(str(reference)).suffix.lower(), "application/octet-stream")


def product_image_source(reference: str | None) -> tuple[Path | io.BytesIO, str] | None:
    """Read through the authenticated ERP route, without a public object URL."""
    if not reference or not image_key(reference):
        return None
    if _spaces_enabled():
        try:
            response = _spaces_client().get_object(
                Bucket=current_app.config["SPACES_BUCKET"],
                Key=_spaces_object_key(reference),
            )
            body = response["Body"]
            try:
                payload = body.read(MAX_FINAL_IMAGE_BYTES + 1)
            finally:
                body.close()
            if not payload or len(payload) > MAX_FINAL_IMAGE_BYTES:
                current_app.logger.warning("Invalid Product Image object size.")
                return None
            return io.BytesIO(payload), _image_mimetype(reference)
        except Exception as exc:
            code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
            if code not in {"NoSuchKey", "404", "NotFound"}:
                # Avoid logging provider responses, credentials or signed URLs.
                current_app.logger.warning("Unable to read Product Image from persistent storage.")
            # Never silently use ephemeral files when persistent storage is configured.
            return None
    path = image_path(reference)
    return (path, _image_mimetype(reference)) if path is not None else None


def _storage_root() -> Path:
    configured = current_app.config.get("PRODUCT_IMAGE_STORAGE_DIR")
    if configured:
        root = Path(str(configured)).expanduser()
        if not root.is_absolute():
            root = Path(current_app.instance_path) / root
    else:
        # Product images are persistent ERP data, not code.  Keep the default
        # outside the replaceable code folder so code-only upgrades/restarts do
        # not orphan the database reference.  Example:
        #   <parent>/Company_ERP/   (code)
        #   <parent>/data/product_images/   (persistent images)
        project_root = Path(current_app.root_path).resolve().parent
        root = project_root.parent / "data" / "product_images"
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() == "life":
        root = root / "sierra_life"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _legacy_storage_root() -> Path:
    """Previous Phase 5B storage root, retained read/delete compatibility only."""
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() == "life":
        return _storage_root()
    return (Path(current_app.instance_path) / "product_images").resolve()


def _extension(filename: str) -> str:
    name = str(filename or "").strip()
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _safe_storage_path(reference: str, *, root: Path | None = None) -> Path:
    value = str(reference or "").replace("\\", "/").strip()
    if not value.startswith(PRODUCT_IMAGE_PREFIX):
        raise ItemValidationError("Invalid Product Image reference.")
    relative = value[len(PRODUCT_IMAGE_PREFIX):]
    if not relative or relative.startswith("/") or ".." in Path(relative).parts:
        raise ItemValidationError("Invalid Product Image reference.")
    storage_root = (root or _storage_root()).resolve()
    path = (storage_root / relative).resolve()
    if path != storage_root and storage_root not in path.parents:
        raise ItemValidationError("Invalid Product Image reference.")
    return path


def image_key(reference: str | None) -> str | None:
    if not reference:
        return None
    value = str(reference).replace("\\", "/").strip()
    if not value.startswith(PRODUCT_IMAGE_PREFIX):
        return None
    key = value[len(PRODUCT_IMAGE_PREFIX):]
    if not key or key.startswith("/") or ".." in Path(key).parts:
        return None
    return key


def image_path(reference: str | None) -> Path | None:
    if not reference:
        return None
    try:
        primary = _safe_storage_path(reference)
        if primary.is_file():
            return primary
        legacy_root = _legacy_storage_root()
        if legacy_root != _storage_root():
            legacy = _safe_storage_path(reference, root=legacy_root)
            if legacy.is_file():
                return legacy
    except ItemValidationError:
        return None
    return None


def _decoded_has_transparency(image: Image.Image) -> bool:
    return image.mode in {"RGBA", "LA"} or (image.mode == "P" and "transparency" in image.info)


def _clean_oriented_image(image: Image.Image) -> Image.Image:
    """Return a metadata-free RGB/RGBA image with EXIF orientation applied."""
    has_transparency = _decoded_has_transparency(image)
    oriented = ImageOps.exif_transpose(image)
    # Converting to a fresh pixel image intentionally discards EXIF/GPS/camera,
    # ICC and other source metadata.  Alpha is retained where present.
    return oriented.convert("RGBA" if has_transparency else "RGB")


def _resized_copy(image: Image.Image, max_dimension: int) -> Image.Image:
    width, height = image.size
    longest = max(width, height)
    if longest <= max_dimension:
        return image.copy()
    scale = max_dimension / float(longest)
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


def _encode_png(image: Image.Image, colors: int | None = None) -> bytes:
    candidate = image
    quantized = None
    try:
        if colors is not None:
            if image.mode == "RGBA":
                method = Image.Quantize.FASTOCTREE
            else:
                method = Image.Quantize.MEDIANCUT
            quantized = image.quantize(
                colors=int(colors),
                method=method,
                dither=Image.Dither.FLOYDSTEINBERG,
            )
            candidate = quantized
        output = io.BytesIO()
        # No metadata is supplied here by design.  The resulting stored PNG is
        # a normalized display asset, not a copy of the user's camera file.
        candidate.save(output, format="PNG", optimize=True, compress_level=9)
        return output.getvalue()
    finally:
        if quantized is not None:
            quantized.close()


def _normalized_png_bytes(image: Image.Image) -> bytes:
    """Choose the highest useful candidate that satisfies the strict 500 KB cap."""
    previous_shape: tuple[int, int, int | None] | None = None
    for max_dimension, colors in _OPTIMIZATION_PLAN:
        resized = _resized_copy(image, max_dimension)
        try:
            shape = (resized.width, resized.height, colors)
            if shape == previous_shape:
                continue
            previous_shape = shape
            encoded = _encode_png(resized, colors=colors)
            if len(encoded) <= MAX_FINAL_IMAGE_BYTES:
                return encoded
        finally:
            resized.close()
    raise ItemValidationError(
        "Product Image could not be optimized below 500 KB without reducing it below the safe quality limit. "
        "Please choose a simpler or lower-detail image."
    )


def save_optimized_product_image(upload: FileStorage | None) -> str | None:
    """Validate, orient, normalize and atomically store one Product Image as PNG.

    The source may be JPG/JPEG/PNG/WEBP and may be larger than the final asset.
    PostgreSQL stores only the returned relative file reference.  Processing is
    performed once at upload/replacement time; normal page/3D loads reuse the
    resulting PNG directly.
    """
    if upload is None or not str(upload.filename or "").strip():
        return None

    ext = _extension(upload.filename)
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ItemValidationError("Product Image must be JPG, JPEG, PNG or WEBP.")

    stream = upload.stream
    try:
        stream.seek(0)
    except Exception:
        pass
    raw = stream.read(MAX_SOURCE_IMAGE_BYTES + 1)
    if len(raw) > MAX_SOURCE_IMAGE_BYTES:
        raise ItemValidationError("Product Image source file must be 12 MB or smaller.")
    if not raw:
        raise ItemValidationError("Product Image is empty.")

    image: Image.Image | None = None
    cleaned: Image.Image | None = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            probe = Image.open(io.BytesIO(raw))
            detected_format = probe.format
            probe.verify()
        if detected_format not in ALLOWED_DECODED_FORMATS:
            raise ItemValidationError("Product Image must contain a valid JPG, JPEG, PNG or WEBP image.")

        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(raw))
            # Product Image is a static display asset.  If a supported container
            # has multiple frames, use its first decoded frame only.
            try:
                image.seek(0)
            except EOFError:
                pass
            image.load()

        if image.width < 1 or image.height < 1 or image.width > 12000 or image.height > 12000:
            raise ItemValidationError("Product Image dimensions are invalid or too large.")

        cleaned = _clean_oriented_image(image)
        encoded = _normalized_png_bytes(cleaned)
    except ItemValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ItemValidationError("Product Image is not a valid supported image.") from exc
    finally:
        if cleaned is not None:
            cleaned.close()
        if image is not None:
            image.close()

    # Random server-generated filename prevents path traversal and also gives
    # browser-cache safety when an Item image is replaced.
    filename = f"{secrets.token_hex(20)}.png"
    reference = f"{PRODUCT_IMAGE_PREFIX}{filename}"
    if _spaces_enabled():
        try:
            _spaces_client().put_object(
                Bucket=current_app.config["SPACES_BUCKET"],
                Key=_spaces_object_key(reference),
                Body=encoded,
                ContentType="image/png",
                CacheControl="private, max-age=86400",
            )
        except Exception as exc:
            raise ItemValidationError("Unable to save the optimized Product Image to persistent storage.") from exc
        return reference

    root = _storage_root()
    final_path = root / filename
    temp_path = root / f".{filename}.{secrets.token_hex(6)}.tmp"
    try:
        temp_path.write_bytes(encoded)
        if temp_path.stat().st_size > MAX_FINAL_IMAGE_BYTES:
            raise ItemValidationError("Optimized Product Image exceeds the 500 KB storage limit.")
        temp_path.replace(final_path)
    except ItemValidationError:
        temp_path.unlink(missing_ok=True)
        final_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        temp_path.unlink(missing_ok=True)
        final_path.unlink(missing_ok=True)
        raise ItemValidationError("Unable to save the optimized Product Image.") from exc

    return f"{PRODUCT_IMAGE_PREFIX}{filename}"


def delete_product_image(reference: str | None) -> None:
    if not reference:
        return
    if _spaces_enabled():
        try:
            _spaces_client().delete_object(
                Bucket=current_app.config["SPACES_BUCKET"],
                Key=_spaces_object_key(reference),
            )
        except Exception:
            # Cleanup must not invalidate an otherwise committed Item update.
            current_app.logger.warning("Unable to remove Product Image from persistent storage.")
        return
    try:
        roots = [_storage_root()]
        legacy = _legacy_storage_root()
        if legacy not in roots:
            roots.append(legacy)
        for root in roots:
            _safe_storage_path(reference, root=root).unlink(missing_ok=True)
    except (ItemValidationError, OSError):
        # File cleanup must never invalidate an otherwise committed Item update.
        current_app.logger.warning("Unable to remove Product Image file %r", reference, exc_info=True)
