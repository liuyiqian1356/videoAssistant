"""OCR-driven batch rename: read text out of an image or PDF's first page,
pull a new filename out of it with a regex, rename the file.

RapidOCR/PyMuPDF/Pillow are imported lazily inside the functions that need
them (not at module load time) so the rest of the app -- and this module's
own unit tests -- can run without the ~250MB of OCR/image dependencies
installed. Install them (see client/requirements.txt) before packaging.
"""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
PDF_SUFFIX = ".pdf"

_ocr_engine = None


def _get_ocr_engine():
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr import RapidOCR  # heavy import, done once

        _ocr_engine = RapidOCR()
    return _ocr_engine


def _load_image_array(path: Path):
    if path.suffix.lower() == PDF_SUFFIX:
        import fitz  # PyMuPDF

        doc = fitz.open(str(path))
        page = doc.load_page(0)
        pix = page.get_pixmap(dpi=200)
        import numpy as np

        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        if pix.n == 4:
            img = img[:, :, :3]
        return img[:, :, ::-1]  # RGB -> BGR to match cv2/RapidOCR's expected layout

    from PIL import Image
    import numpy as np

    with Image.open(path) as im:
        return np.array(im.convert("RGB"))[:, :, ::-1]


def extract_text(path: Path) -> str:
    """Runs OCR on a single file's first page/frame, returns the
    concatenated recognized text lines in reading order."""
    engine = _get_ocr_engine()
    img = _load_image_array(path)
    result = engine(img)
    txts = getattr(result, "txts", None)
    if not txts:
        return ""
    return "\n".join(txts)


@dataclasses.dataclass
class RenameResult:
    source: Path
    new_name: str | None
    target: Path | None
    ok: bool
    message: str


_INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|\r\n]+')


def _sanitize_filename(raw: str) -> str:
    cleaned = _INVALID_FILENAME_CHARS.sub("_", raw.strip())
    return cleaned[:150]  # stay well under Windows' 260-char path limit


def extract_name_from_text(text: str, pattern: re.Pattern) -> str | None:
    """Pure text -> filename-stem logic, kept separate from the OCR call so
    it's unit-testable without the OCR dependencies installed. `pattern`
    must have a named group `name`."""
    match = pattern.search(text)
    if not match:
        return None
    return _sanitize_filename(match.group("name")) or None


def plan_rename(path: Path, pattern: re.Pattern, extension_override: str | None = None) -> RenameResult:
    """Runs OCR on `path`, applies `pattern` to the recognized text, and
    returns the rename that *would* happen -- callers decide whether to
    actually move the file."""
    try:
        text = extract_text(path)
    except Exception as e:  # OCR/model/file errors all land here
        return RenameResult(path, None, None, False, f"OCR 失败：{e}")

    new_stem = extract_name_from_text(text, pattern)
    if not new_stem:
        return RenameResult(path, None, None, False, "未匹配到可用于命名的文本")

    ext = extension_override or path.suffix
    target = path.with_name(new_stem + ext)
    return RenameResult(path, new_stem, target, True, "")


def apply_rename(result: RenameResult, overwrite: bool = False) -> RenameResult:
    if not result.ok or result.target is None:
        return result
    if result.target.exists() and not overwrite:
        return dataclasses.replace(result, ok=False, message="目标文件名已存在")
    result.source.rename(result.target)
    return result


def iter_candidate_files(folder: Path):
    for p in sorted(folder.iterdir()):
        if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES | {PDF_SUFFIX}:
            yield p
