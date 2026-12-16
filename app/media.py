import io
import re
import uuid
from pathlib import Path

from PIL import Image

from app.adapters import XIAOHONGSHU
from app.db import DATA

MAX_MB = XIAOHONGSHU["image_max_mb"]
MAX_BYTES = MAX_MB * 1024 * 1024
FORMATS = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "WEBP": ".webp",
}
MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
STORED_NAME = re.compile(r"^[0-9a-f]{32}\.(jpg|png|webp|gif)$")


class ImageRejected(Exception):
    def __init__(self, code: str):
        self.code = code


def display_name(filename: str) -> str:
    name = Path(filename or "").name.strip()
    if not name or name in {".", ".."}:
        return "图片"
    return name[:80]


def inspect_image(data: bytes) -> tuple[str, int, int]:
    if not data:
        raise ImageRejected("read")
    if len(data) > MAX_BYTES:
        raise ImageRejected("size")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            fmt = "JPEG" if image.format == "MPO" else image.format
            width, height = image.size
    except ImageRejected:
        raise
    except Exception as exc:
        raise ImageRejected("read") from exc
    ext = FORMATS.get(fmt or "")
    if ext is None or width <= 0 or height <= 0:
        raise ImageRejected("type")
    return ext, width, height


def write_original(work_id: int, data: bytes, ext: str) -> str:
    directory = DATA / "assets" / str(work_id)
    directory.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{ext}"
    (directory / stored_name).write_bytes(data)
    return stored_name


def original_path(work_id: int, stored_name: str) -> Path | None:
    if not STORED_NAME.fullmatch(stored_name):
        return None
    root = (DATA / "assets" / str(work_id)).resolve()
    path = (root / stored_name).resolve()
    if path.parent != root:
        return None
    return path


def remove_original(work_id: int, stored_name: str) -> None:
    path = original_path(work_id, stored_name)
    if path is not None and path.exists():
        path.unlink()
