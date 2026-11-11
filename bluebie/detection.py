"""YOLO blueberry detection and image helpers."""

from __future__ import annotations

import base64
import io
import math
import os
import threading
import zipfile

import cv2
import numpy as np
import torch
from PIL import Image
from ultralytics import YOLO

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Detection label ids used internally
LABEL_IDS = {"green": 0, "ripe": 1}
LABEL_NAMES = {0: "green", 1: "ripe"}
LABEL_COLORS_BGR = {0: (0, 255, 0), 1: (0, 0, 255)}  # BGR: green, red

# ============================================================
# MODEL PATHS
# ============================================================
MODEL_DIR = os.path.join(BASE_DIR, "models")
YOLO_MODEL_PATH = os.path.join(MODEL_DIR, "best.pt")

# Faster CPU model (~2x, identical detections). The Docker build creates it with:
#   YOLO("models/best.pt").export(format="openvino", imgsz=640, dynamic=True, batch=6)
# (dynamic batch is required: tiles are sent 6 at a time.) Used automatically if
# present; set USE_OPENVINO=false to force PyTorch.
YOLO_OPENVINO_DIR = os.path.join(MODEL_DIR, "best_openvino_model")

# Longest image side (px) used for the on-screen viewer.
# Display only - the analysis and the downloaded files use full resolution.
DISPLAY_MAX_SIDE = 1800

# YOLO is run ONCE at this low confidence; the sidebar slider then simply
# filters the stored detections (instant, no re-inference).
CONF_FLOOR = 0.05

YOLO_TILE = 640
YOLO_BATCH = 6

# The image is resized to this fraction of its size (same factor for width
# and height, so the aspect ratio never changes) BEFORE detection.
# Set to 1.0 to analyse at full resolution.
RESIZE_SCALE = 1.0

# ============================================================
# DEVICE (CPU only)
# ============================================================
DEVICE = torch.device("cpu")

# CPU threads used by PyTorch. Defaults to all cores; set TORCH_THREADS to
# leave room for other services on a shared server.
TORCH_THREADS = int(os.environ.get("TORCH_THREADS", "0")) or (os.cpu_count() or 1)
torch.set_num_threads(max(1, TORCH_THREADS))

# Refuse absurdly large images (decompression-bomb guard). 150 MP covers any
# normal camera / drone photo.
Image.MAX_IMAGE_PIXELS = int(os.environ.get("MAX_IMAGE_PIXELS", 150_000_000))


# ============================================================
# MODEL LOADER (one model per server process, shared by all sessions)
# ============================================================
_model = None
_model_is_openvino = False
_model_guard = threading.Lock()
_inference_lock = threading.Lock()
_ready = threading.Event()


def load_yolo_model():
    """Returns (model, is_openvino). Loaded once; thread-safe."""

    global _model, _model_is_openvino

    with _model_guard:
        if _model is None:
            use_ov = os.environ.get("USE_OPENVINO", "auto").lower() != "false"
            if use_ov and os.path.isdir(YOLO_OPENVINO_DIR):
                _model, _model_is_openvino = YOLO(YOLO_OPENVINO_DIR, task="detect"), True
            else:
                _model, _model_is_openvino = YOLO(YOLO_MODEL_PATH), False
        return _model, _model_is_openvino


def model_backend() -> str:
    if not _ready.is_set():
        return "loading"
    return "OpenVINO" if _model_is_openvino else "PyTorch"


def warm_up() -> None:
    """Load the model and run one dummy tile so the first real user does not wait."""

    model, is_ov = load_yolo_model()
    with _inference_lock:
        detect_raw(np.zeros((YOLO_TILE, YOLO_TILE, 3), np.uint8), model, is_ov)
    _ready.set()


def start_warm_up() -> None:
    """Idempotent background warm-up (called at server start)."""

    if not getattr(start_warm_up, "_started", False):
        start_warm_up._started = True
        threading.Thread(target=warm_up, name="model-warmup", daemon=True).start()


def model_ready() -> bool:
    return _ready.is_set()


def inference_lock():
    """
    One process-wide lock shared by all sessions. The model already uses
    every CPU core, so running two analyses at once only makes both slower
    (and the shared YOLO object is not guaranteed thread-safe). Other users
    simply wait their turn.
    """

    return _inference_lock


# ============================================================
# YOLO DETECTION (runs once per image, at a low confidence floor)
# ============================================================
def detect_raw(image_bgr, model, is_openvino, tile_size=YOLO_TILE, progress=None):
    """
    Tiles the image, runs YOLO on CPU once at CONF_FLOOR and
    returns every detection in full-image coordinates:

        {"boxes": (N,4) float32, "scores": (N,), "labels": (N,) int}

    labels: 0 = green (immature), 1 = ripe.
    The confidence slider filters these arrays afterwards, so moving the
    slider never needs another model run.
    """

    h, w = image_bgr.shape[:2]

    padded_w = math.ceil(w / tile_size) * tile_size
    padded_h = math.ceil(h / tile_size) * tile_size

    padded = cv2.copyMakeBorder(
        image_bgr,
        0, padded_h - h,
        0, padded_w - w,
        cv2.BORDER_CONSTANT,
        value=(0, 0, 0)
    )

    tiles = []
    positions = []

    for y in range(0, padded_h, tile_size):
        for x in range(0, padded_w, tile_size):
            tiles.append(padded[y:y + tile_size, x:x + tile_size])
            positions.append((x, y))

    all_boxes, all_scores, all_labels = [], [], []

    predict_kwargs = dict(
        conf=CONF_FLOOR,
        imgsz=tile_size,
        verbose=False,
    )

    if not is_openvino:
        predict_kwargs.update(device="cpu", batch=YOLO_BATCH, half=False)

    # progress(fraction, text) is optional so warm-up can run without the UI
    report = progress or (lambda frac, text: None)
    report(0.0, "Detecting blueberries...")

    for b in range(0, len(tiles), YOLO_BATCH):

        chunk = tiles[b:b + YOLO_BATCH]
        chunk_pos = positions[b:b + YOLO_BATCH]

        with torch.inference_mode():
            results = model.predict(source=chunk, **predict_kwargs)

        for result, (tx, ty) in zip(results, chunk_pos):

            if result.boxes is None or len(result.boxes) == 0:
                continue

            lab_map = {
                int(i): LABEL_IDS.get(str(n).lower(), -1)
                for i, n in result.names.items()
            }

            xyxy = result.boxes.xyxy.cpu().numpy().astype(np.float32)
            conf_ = result.boxes.conf.cpu().numpy().astype(np.float32)
            cls = result.boxes.cls.cpu().numpy().astype(int)

            labels = np.array([lab_map.get(int(c), -1) for c in cls])

            xyxy += np.array([tx, ty, tx, ty], dtype=np.float32)

            # drop unknown classes and boxes lying fully in the padding
            keep = (labels >= 0) & (xyxy[:, 0] < w) & (xyxy[:, 1] < h)

            if not keep.any():
                continue

            xyxy = xyxy[keep]
            xyxy[:, [0, 2]] = np.clip(xyxy[:, [0, 2]], 0, w - 1)
            xyxy[:, [1, 3]] = np.clip(xyxy[:, [1, 3]], 0, h - 1)

            all_boxes.append(xyxy)
            all_scores.append(conf_[keep])
            all_labels.append(labels[keep])

        report(
            min(1.0, (b + YOLO_BATCH) / len(tiles)),
            f"Detecting blueberries... "
            f"{min(b + YOLO_BATCH, len(tiles))}/{len(tiles)} tiles"
        )

    if all_boxes:
        return {
            "boxes": np.concatenate(all_boxes),
            "scores": np.concatenate(all_scores),
            "labels": np.concatenate(all_labels),
        }

    return {
        "boxes": np.zeros((0, 4), dtype=np.float32),
        "scores": np.zeros((0,), dtype=np.float32),
        "labels": np.zeros((0,), dtype=int),
    }


def filter_dets(raw, conf):
    """Keep detections with score >= conf (instant)."""

    keep = raw["scores"] >= (conf - 1e-9)

    return raw["boxes"][keep], raw["labels"][keep]


def draw_detections(img_bgr, boxes, labels, factor=1.0):
    """
    Draws boxes only (no text labels - the viewer shows a colour legend)
    on a copy of img_bgr. `factor` rescales box coordinates (used when
    drawing on the smaller display image). Line width scales with the
    image so boxes stay visible on big photos.
    """

    out = img_bgr.copy()

    h, w = out.shape[:2]

    s = max(1.0, max(h, w) / 1500.0)
    thickness = max(1, int(round(2 * s)))

    for (x1, y1, x2, y2), lab in zip(boxes * factor, labels):

        color = LABEL_COLORS_BGR[int(lab)]

        cv2.rectangle(
            out,
            (int(x1), int(y1)),
            (int(x2), int(y2)),
            color,
            thickness
        )

    return out


# ============================================================
# DISPLAY HELPERS
# ============================================================
def make_display(image_bgr, max_side=DISPLAY_MAX_SIDE):
    """Downscaled copy for on-screen use. Returns (image, factor)."""

    h, w = image_bgr.shape[:2]

    f = min(1.0, max_side / max(h, w))

    if f >= 1.0:
        return image_bgr, 1.0

    disp = cv2.resize(
        image_bgr,
        (int(w * f), int(h * f)),
        interpolation=cv2.INTER_AREA
    )

    return disp, f


def to_b64_jpeg(img_bgr, quality=85):

    ok, buf = cv2.imencode(
        ".jpg",
        img_bgr,
        [cv2.IMWRITE_JPEG_QUALITY, quality]
    )

    return base64.b64encode(buf.tobytes()).decode("ascii")


def build_zip(detection, boxes, labels, conf):
    """ZIP containing the analysed image and its detection image, same size."""

    annotated = draw_detections(
        detection["image_bgr"],
        boxes,
        labels,
        1.0
    )

    ok, buf = cv2.imencode(
        ".jpg",
        annotated,
        [cv2.IMWRITE_JPEG_QUALITY, 95]
    )

    ok_o, buf_o = cv2.imencode(
        ".jpg",
        detection["image_bgr"],
        [cv2.IMWRITE_JPEG_QUALITY, 95]
    )

    stem, ext = os.path.splitext(detection["name"])

    zbuf = io.BytesIO()

    # ZIP_STORED: JPEG/PNG data is already compressed, so this is fastest
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_STORED) as zf:

        zf.writestr(f"{stem}_original.jpg", buf_o.tobytes())
        zf.writestr(f"{stem}_detected_conf{conf:.2f}.jpg", buf.tobytes())

    return zbuf.getvalue()


def pil_to_bgr(pil_img):

    return cv2.cvtColor(np.array(pil_img.convert("RGB")), cv2.COLOR_RGB2BGR)


def resize_for_analysis(image_bgr):
    """Apply RESIZE_SCALE (aspect ratio preserved)."""

    if RESIZE_SCALE == 1.0:
        return image_bgr

    h, w = image_bgr.shape[:2]

    new_w = max(1, int(round(w * RESIZE_SCALE)))
    new_h = max(1, int(round(h * RESIZE_SCALE)))

    return cv2.resize(
        image_bgr,
        (new_w, new_h),
        interpolation=cv2.INTER_AREA
    )


# ============================================================
# UPLOADS AND PREVIEWS
# ============================================================
def decode_upload(data: bytes):
    """Uploaded file bytes -> BGR array at analysis size (EXIF rotation applied)."""

    from PIL import ImageOps

    pil = Image.open(io.BytesIO(data))
    pil = ImageOps.exif_transpose(pil).convert("RGB")
    return resize_for_analysis(pil_to_bgr(pil))


def encode_preview(image_bgr, max_side=720, quality=80):
    """Small un-annotated JPEG kept in the history. Returns (bytes, scale)."""

    small, f = make_display(image_bgr, max_side)
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes(), f


def decode_jpeg(data: bytes):
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
