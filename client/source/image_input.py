"""Image input provided by the user or an already-authorized caller.

Only one still JPEG/PNG; pixels are decoded and re-encoded into an
in-memory JPEG. Never upload, persist, log, or return the original metadata.
"""
import base64
import binascii
import io
from pathlib import Path
import warnings

from PIL import Image, ImageOps

from bridge import SkipQuestion

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_SOURCE_PIXELS = 24_000_000
MAX_SOURCE_SIDE = 8192
MAX_SEND_SIDE = 2048
MAX_IMAGE_B64 = 1_600_000
FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}


class LocalImageError(SkipQuestion):
    """A safe, controlled local rejection. No file paths or contents."""


def _invalid():
    return LocalImageError("图片无法完整读取，请选择有效的单张 JPG/JPEG/PNG 图片。")


def _check_image(im, expected):
    if im.format != expected or getattr(im, "n_frames", 1) != 1:
        raise _invalid()
    w, h = im.size
    if (not 0 < w <= MAX_SOURCE_SIDE or not 0 < h <= MAX_SOURCE_SIDE
            or w * h > MAX_SOURCE_PIXELS):
        raise LocalImageError("图片尺寸超过本机限制（最长边8192像素、总像素2400万）。")


def _normalized_jpeg(raw, expected):
    # Ensure there is a complete stream, not merely a recognizable header.
    if not raw or expected not in ("JPEG", "PNG"):
        raise _invalid()
    if expected == "JPEG" and not (raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9")):
        raise _invalid()
    if expected == "PNG" and not (raw.startswith(b"\x89PNG\r\n\x1a\n")
                                  and raw.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82")):
        raise _invalid()
    try:
        with warnings.catch_warnings():
            # Pillow may warn about malformed metadata; never emit decoder text.
            warnings.simplefilter("error")
            with Image.open(io.BytesIO(raw), formats=[expected]) as probe:
                _check_image(probe, expected)
                probe.verify()
            with Image.open(io.BytesIO(raw), formats=[expected]) as original:
                _check_image(original, expected)
                original.load()
                oriented = ImageOps.exif_transpose(original)
                # Thumbnail before copying. Alpha is flattened on white; fresh
                # RGB pixels intentionally carry no EXIF, PNG tags or ICC profile.
                oriented.thumbnail((MAX_SEND_SIDE, MAX_SEND_SIDE), Image.Resampling.LANCZOS)
                rgb = Image.new("RGB", oriented.size, "white")
                with oriented.convert("RGBA") as rgba:
                    rgb.paste(rgba, mask=rgba.getchannel("A"))
                try:
                    for quality in (88, 80, 72, 60):
                        with io.BytesIO() as buf:
                            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
                            encoded = base64.b64encode(buf.getvalue()).decode("ascii")
                        if len(encoded) <= MAX_IMAGE_B64:
                            return encoded
                finally:
                    rgb.close()
                    if oriented is not original:
                        oriented.close()
        raise LocalImageError("图片编码后超过本机发送限制，请缩小图片。")
    except LocalImageError:
        raise
    except Exception:
        # Decoder exceptions can expose the complete path or metadata.
        raise _invalid() from None


def load_local_image(path):
    """Read exactly one explicitly selected file; return sanitized JPEG base64."""
    try:
        selected = Path(path)
        expected = FORMATS.get(selected.suffix.casefold())
        if expected is None:
            raise LocalImageError("只支持单张 JPG/JPEG/PNG 图片。")
        if str(selected).startswith(("\\\\", "//")):
            raise LocalImageError("请选择本机图片，不直接读取网络路径。")
        if not selected.is_file():
            raise _invalid()
        with selected.open("rb") as source:
            raw = source.read(MAX_FILE_BYTES + 1)
    except LocalImageError:
        raise
    except Exception:
        raise _invalid() from None
    if len(raw) > MAX_FILE_BYTES:
        raise LocalImageError("图片文件超过20MB，请缩小图片。")
    return _normalized_jpeg(raw, expected)


def normalize_jpeg_base64(picture):
    """Verify and strip metadata from a supplied bounded JPEG base64 string."""
    if type(picture) is not str or not 0 < len(picture) <= MAX_IMAGE_B64:
        raise _invalid()
    try:
        raw = base64.b64decode(picture, validate=True)
    except (ValueError, binascii.Error):
        raise _invalid() from None
    return _normalized_jpeg(raw, "JPEG")


def image_part(picture):
    """The Responses API image part; strict decode at the final send boundary."""
    return {"type": "input_image",
            "image_url": "data:image/jpeg;base64," + normalize_jpeg_base64(picture),
            "detail": "auto"}
