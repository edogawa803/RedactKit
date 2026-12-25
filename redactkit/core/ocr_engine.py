from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .schemas import model_path

_local = threading.local()
_sess_patch_lock = threading.Lock()
_sess_patched = False


def _patch_ocr_session_options() -> None:
    """修复 rapidocr-onnxruntime 默认关闭内存池、自旋抢核导致的 CPU 卡顿（实测单页 19.5s 降到 ~2.3s）。"""
    global _sess_patched
    if _sess_patched:
        return
    with _sess_patch_lock:
        if _sess_patched:
            return
        from onnxruntime import SessionOptions, GraphOptimizationLevel, InferenceSession, ExecutionMode
        from rapidocr_onnxruntime.utils import OrtInferSession

        def _fast_session_init(self, config):
            so = SessionOptions()
            so.log_severity_level = 4
            so.enable_cpu_mem_arena = True
            so.graph_optimization_level = GraphOptimizationLevel.ORT_ENABLE_ALL
            so.execution_mode = ExecutionMode.ORT_SEQUENTIAL
            so.intra_op_num_threads = 4
            so.inter_op_num_threads = 1
            try:
                so.add_session_config_entry("session.intra_op.allow_spinning", "0")
            except Exception:
                pass
            model_path = config["model_path"]
            # 若模型路径含中文，onnxruntime 在 Windows 下需读字节
            import os
            if not str(model_path).isascii():
                with open(model_path, "rb") as f:
                    self.session = InferenceSession(f.read(), sess_options=so, providers=["CPUExecutionProvider"])
            else:
                self.session = InferenceSession(str(model_path), sess_options=so, providers=["CPUExecutionProvider"])

        if not getattr(OrtInferSession, "_xiaohai_fast_session", False):
            OrtInferSession.__init__ = _fast_session_init
            OrtInferSession._xiaohai_fast_session = True
        _sess_patched = True


def get_ocr():
    """线程本地独立 RapidOCR 实例，优先加载 PP-OCRv4 模型；关闭方向分类并增大识别批量以提速。"""
    ocr = getattr(_local, "ocr_engine", None)
    if ocr is None:
        _patch_ocr_session_options()
        from rapidocr_onnxruntime import RapidOCR

        det = model_path("ch_PP-OCRv4_det_infer.onnx")
        rec = model_path("ch_PP-OCRv4_rec_infer.onnx")
        cls = model_path("ch_ppocr_mobile_v2.0_cls_infer.onnx")
        if det.exists() and rec.exists():
            kwargs = {"det_model_path": str(det), "rec_model_path": str(rec)}
            if cls.exists():
                kwargs["cls_model_path"] = str(cls)
            ocr = RapidOCR(**kwargs)
        else:
            ocr = RapidOCR()
        ocr.use_angle_cls = False
        try:
            ocr.text_recognizer.batch_num = 16
        except Exception:
            pass
        _local.ocr_engine = ocr
    return ocr


@dataclass
class OCRBox:
    box: list[list[float]]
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


def red_ink_suppression_image(img_bgr: np.ndarray) -> np.ndarray:
    """将红色印章墨迹涂白，用于二次 OCR 找回被公章压住而漏检的印刷体文字。"""
    import cv2

    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    mask1 = cv2.inRange(hsv, (0, 55, 60), (14, 255, 255))
    mask2 = cv2.inRange(hsv, (155, 55, 60), (180, 255, 255))
    mask = cv2.bitwise_or(mask1, mask2)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    dilated = cv2.dilate(mask, kernel, iterations=1)
    out = img_bgr.copy()
    out[dilated > 0] = (255, 255, 255)
    return out


def detect_color_seals(img_bgr: np.ndarray, red: bool = True, blue: bool = True) -> list[tuple[int, int, int, int]]:
    """红章与蓝章的 OpenCV 颜色区间 + 椭圆闭运算 + 轮廓筛选检测。"""
    import cv2

    h, w = img_bgr.shape[:2]
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    mask = np.zeros((h, w), dtype=np.uint8)
    if red:
        mask1 = cv2.inRange(hsv, (0, 50, 65), (14, 255, 255))
        mask2 = cv2.inRange(hsv, (155, 50, 65), (180, 255, 255))
        mask = cv2.bitwise_or(mask, cv2.bitwise_or(mask1, mask2))
    if blue:
        # 蓝色印章常见色相区间 H 95~130
        maskb = cv2.inRange(hsv, (95, 60, 70), (130, 255, 255))
        mask = cv2.bitwise_or(mask, maskb)
    if not mask.any():
        return []

    # 用大范围膨胀把同一枚印章的内星、外圈文字、弧形残片桥接成同一团簇，再按原始墨迹像素求外接框
    bridge = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (95, 95))
    grouped = cv2.dilate(mask, bridge)
    contours, _ = cv2.findContours(grouped, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    min_pixels = max(350, int((h * w) * 0.00016))
    rects: list[tuple[int, int, int, int]] = []
    pad = max(14, int(min(h, w) * 0.012))
    for c in contours:
        gx, gy, gw, gh = cv2.boundingRect(c)
        x0g, y0g = max(0, gx - 10), max(0, gy - 10)
        x1g, y1g = min(w, gx + gw + 10), min(h, gy + gh + 10)
        sub = mask[y0g:y1g, x0g:x1g] > 0
        pix_cnt = int(sub.sum())
        if pix_cnt < min_pixels:
            continue
        ys, xs = np.where(sub)
        ix0, iy0 = x0g + int(xs.min()), y0g + int(ys.min())
        ix1, iy1 = x0g + int(xs.max()), y0g + int(ys.max())
        bw, bh = ix1 - ix0 + 1, iy1 - iy0 + 1
        touches_edge = ix0 <= 12 or iy0 <= 12 or ix1 >= w - 12 or iy1 >= h - 12
        if touches_edge:
            ok = max(bw, bh) >= 45 and min(bw, bh) >= 12
        else:
            ok = bw >= 40 and bh >= 40 and max(bw / max(bh, 1), bh / max(bw, 1)) <= 3.2
        if ok:
            rects.append((max(0, ix0 - pad), max(0, iy0 - pad), min(w, ix1 + pad), min(h, iy1 + pad)))

    merged: list[list[int]] = []
    for r in sorted(rects):
        if merged:
            m = merged[-1]
            if not (r[0] > m[2] + 40 or r[2] < m[0] - 40 or r[1] > m[3] + 40 or r[3] < m[1] - 40):
                m[0] = min(m[0], r[0]); m[1] = min(m[1], r[1])
                m[2] = max(m[2], r[2]); m[3] = max(m[3], r[3])
                continue
        merged.append([r[0], r[1], r[2], r[3]])
    return [tuple(m) for m in merged]


def detect_red_seals(img_bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
    """保留兼容旧接口。"""
    return detect_color_seals(img_bgr, red=True, blue=False)


_yunet_ascii_cache: Path | None = None


def _ensure_ascii_model_file(filename: str) -> Path | None:
    """OpenCV DNN C++ 在 Windows 下不支持非 ASCII 路径读取 ONNX，复制到纯 ASCII 目录缓存后使用。"""
    global _yunet_ascii_cache
    if filename == "face_detection_yunet_2023mar.onnx" and _yunet_ascii_cache is not None:
        return _yunet_ascii_cache

    src = model_path(filename)
    if not src.exists():
        return None
    raw = src.read_bytes()
    if str(src).isascii():
        if filename == "face_detection_yunet_2023mar.onnx":
            _yunet_ascii_cache = src
        return src

    import os
    import tempfile
    candidates = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "XiaoHaiRedactModels",
        Path(tempfile.gettempdir()) / "XiaoHaiRedactModels",
        Path("C:\\XiaoHaiRedactModels"),
    ]
    for d in candidates:
        target = d / filename
        if not str(target).isascii():
            continue
        try:
            d.mkdir(parents=True, exist_ok=True)
            if not target.exists() or target.stat().st_size != len(raw):
                target.write_bytes(raw)
            if filename == "face_detection_yunet_2023mar.onnx":
                _yunet_ascii_cache = target
            return target
        except OSError:
            continue
    return None


def _get_face_detector(score: float = 0.65):
    key = f"yunet_{score:.2f}"
    fd = getattr(_local, key, None)
    if fd is None:
        import cv2

        model = _ensure_ascii_model_file("face_detection_yunet_2023mar.onnx")
        if model is None:
            return None
        fd = cv2.FaceDetectorYN_create(str(model), "", (320, 320), score, 0.3, 5000)
        setattr(_local, key, fd)
    return fd


def detect_faces_yunet(img_bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
    """本地 YuNet 轻量人脸检测（离线 MIT 许可模型，CPU 运行）。"""
    h0, w0 = img_bgr.shape[:2]
    max_side = 1280
    scale = min(1.0, max_side / max(w0, h0))
    if scale < 1.0:
        import cv2
        tw, th = max(32, int(w0 * scale)), max(32, int(h0 * scale))
        small = cv2.resize(img_bgr, (tw, th), interpolation=cv2.INTER_AREA)
    else:
        small = img_bgr
        tw, th = w0, h0

    fd = _get_face_detector(0.65)
    if fd is None:
        return []
    fd.setInputSize((tw, th))
    _, faces = fd.detect(small)
    rects: list[tuple[int, int, int, int]] = []
    if faces is None:
        return rects
    inv = 1.0 / scale if scale > 0 else 1.0
    for f in faces:
        x, y, bw, bh = float(f[0]), float(f[1]), float(f[2]), float(f[3])
        if bw < 12 or bh < 12:
            continue
        pad_x, pad_y = bw * 0.08, bh * 0.08
        x0 = max(0, int((x - pad_x) * inv))
        y0 = max(0, int((y - pad_y) * inv))
        x1 = min(w0, int((x + bw + pad_x) * inv) + 1)
        y1 = min(h0, int((y + bh + pad_y) * inv) + 1)
        rects.append((x0, y0, x1, y1))
    return rects


def detect_qr_codes(img_bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
    """OpenCV 自带二维码定位（无需解码内容，破损二维码也可定位）。"""
    import cv2

    detector = getattr(_local, "qr_detector", None)
    if detector is None:
        detector = cv2.QRCodeDetector()
        _local.qr_detector = detector

    h, w = img_bgr.shape[:2]
    rects: list[tuple[int, int, int, int]] = []
    try:
        retval, points = detector.detectMulti(img_bgr)
        if retval and points is not None:
            arr = np.asarray(points, dtype=np.float32).reshape(-1, 4, 2)
            for quad in arr:
                xs, ys = quad[:, 0], quad[:, 1]
                x0, x1 = int(xs.min()), int(xs.max())
                y0, y1 = int(ys.min()), int(ys.max())
                pad = 10
                rects.append((max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad)))
    except cv2.error:
        pass

    if not rects:
        try:
            ok, pts = detector.detect(img_bgr)
            if ok and pts is not None:
                quad = np.asarray(pts, dtype=np.float32).reshape(-1, 2)
                xs, ys = quad[:, 0], quad[:, 1]
                pad = 10
                rects.append((max(0, int(xs.min()) - pad), max(0, int(ys.min()) - pad), min(w, int(xs.max()) + pad), min(h, int(ys.max()) + pad)))
        except cv2.error:
            pass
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
