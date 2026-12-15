"""Remove recognized text from a workbench still, leaving other pixels intact."""

from PIL import Image

from ..subtitle_erase.engine import text_boxes


def clean_still(source, ocr):
    import cv2
    import numpy as np

    with Image.open(source) as image:
        frame = np.asarray(image.convert('RGB')).copy()
    rows = text_boxes(ocr, np.ascontiguousarray(frame[:, :, ::-1]))
    if not rows:
        return None, []

    mask = np.zeros(frame.shape[:2], dtype=np.uint8)
    for _, box in rows:
        cv2.fillConvexPoly(mask, np.asarray(box, dtype=np.int32), 255)
    pad = max(2, round(frame.shape[0] / 240))
    mask = cv2.dilate(mask, np.ones((2 * pad + 1, 2 * pad + 1), dtype=np.uint8))
    repaired = cv2.inpaint(frame, mask, max(3, pad), cv2.INPAINT_TELEA)
    return Image.fromarray(repaired), [text for text, _ in rows]
