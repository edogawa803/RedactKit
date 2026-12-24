from __future__ import annotations

from dataclasses import dataclass

import numpy as np

_ocr_instance = None


def get_ocr():
    global _ocr_instance
    if _ocr_instance is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr_instance = RapidOCR()
    return _ocr_instance


@dataclass
class OCRBox:
    box: list[list[float]]  # 4 点多边形
    text: str
    score: float

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        xs = [p[0] for p in self.box]
        ys = [p[1] for p in self.box]
        return int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))


def run_ocr_on_array(img_bgr: np.ndarray) -> list[OCRBox]:
    engine = get_ocr()
    result, _ = engine(img_bgr)
    boxes: list[OCRBox] = []
    for item in result or []:
        try:
            box, text, score = item[0], str(item[1]), float(item[2])
            if text.strip():
                boxes.append(OCRBox(box=box, text=text, score=score))
        except (IndexError, TypeError, ValueError):
            continue
    return boxes


def detect_red_seals(img_bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
    """参考上游 OpenCV 红章检测思路：HSV 双区间红色掩膜 + 形态学闭运算 + 轮廓筛选。"""
    import cv2

    h, w = img_bgr.shape[:2]
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    mask1 = cv2.inRange(hsv, (0, 70, 70), (12, 255, 255))
    mask2 = cv2.inRange(hsv, (156, 70, 70), (180, 255, 255))
    mask = cv2.bitwise_or(mask1, mask2)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    min_area = (h * w) * 0.0012  # 至少占页面千分之一点二，过滤红字碎片
    rects: list[tuple[int, int, int, int]] = []
    for c in contours:
        area = cv2.contourArea(c)
        if area < min_area:
            continue
        x, y, bw, bh = cv2.boundingRect(c)
        ratio = bw / max(bh, 1)
        fill = area / max(bw * bh, 1)
        # 圆形/椭圆章：长宽比 0.6~1.6，填充率适中；也允许边缘/骑缝半章（贴近边缘且宽度或高度明显截断）
        touches_edge = x <= 8 or y <= 8 or (x + bw) >= w - 8 or (y + bh) >= h - 8
        if (0.6 <= ratio <= 1.6 and fill >= 0.18) or (touches_edge and max(bw, bh) >= min(h, w) * 0.08 and fill >= 0.12):
            pad = 8
            x0 = max(0, x - pad)
            y0 = max(0, y - pad)
            x1 = min(w, x + bw + pad)
            y1 = min(h, y + bh + pad)
            rects.append((x0, y0, x1, y1))
    return rects


def apply_region_redaction(img_bgr: np.ndarray, rects: list[tuple[int, int, int, int]], method: str = "fill", color: str = "#000000") -> np.ndarray:
    import cv2

    out = img_bgr.copy()
    if isinstance(color, str) and color.startswith("#") and len(color) == 7:
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        bgr = (b, g, r)
    else:
        bgr = (0, 0, 0)

    for (x0, y0, x1, y1) in rects:
        x0, y0 = max(0, int(x0)), max(0, int(y0))
        x1, y1 = min(out.shape[1], int(x1)), min(out.shape[0], int(y1))
        if x1 <= x0 or y1 <= y0:
            continue
        roi = out[y0:y1, x0:x1]
        if method == "mosaic":
            factor = max(6, min(x1 - x0, y1 - y0) // 10)
            small = cv2.resize(roi, (max(1, (x1 - x0) // factor), max(1, (y1 - y0) // factor)), interpolation=cv2.INTER_LINEAR)
            mosaic = cv2.resize(small, (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST)
            out[y0:y1, x0:x1] = mosaic
        elif method == "blur":
            k = max(15, (min(x1 - x0, y1 - y0) // 3) | 1)
            out[y0:y1, x0:x1] = cv2.GaussianBlur(roi, (k, k), 0)
        else:
            roi[:] = bgr
    return out
