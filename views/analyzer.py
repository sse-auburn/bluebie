"""Analyze one or many images: detect -> view, count, export. Every result is saved to the history."""

import io
import logging
import os
import time
import zipfile

import cv2
import pandas as pd
import streamlit as st
from PIL import Image

from bluebie import analyses
from bluebie.detection import (
    CONF_FLOOR, decode_upload, detect_raw, draw_detections, encode_preview,
    filter_dets, inference_lock, load_yolo_model, make_display, model_backend,
    to_b64_jpeg,
)
from bluebie.ui import current_actor, page_header
from bluebie.viewer import render_viewer

log = logging.getLogger("bluebie.analyzer")

MAX_FILES = int(os.environ.get("MAX_BATCH_FILES", "20"))

page_header("Analyze images", "Upload photos of blueberry plants to count immature and mature berries.")

# ============================================================
# SIDEBAR
# ============================================================
with st.sidebar:
    st.subheader("🎚️ Detection settings")
    conf = st.slider(
        "Confidence threshold",
        min_value=CONF_FLOOR, max_value=0.95, value=analyses.DEFAULT_CONF, step=0.05,
        help=(
            "Only berries detected with at least this confidence are shown and counted. "
            "Lower = more detections (more false positives), higher = fewer but surer. "
            "Changing it is instant - the model is not re-run."
        ),
    )
    st.caption(f"Model: YOLO11l · {model_backend()} on CPU")

# ============================================================
# UPLOAD
# ============================================================
uploaded = st.file_uploader(
    f"Choose up to {MAX_FILES} images (JPG or PNG)",
    type=["jpg", "jpeg", "png"],
    accept_multiple_files=True,
)

if len(uploaded) > MAX_FILES:
    st.warning(f"Only the first {MAX_FILES} images are analysed at a time.")
    uploaded = uploaded[:MAX_FILES]


def file_key(f):
    return getattr(f, "file_id", None) or f"{f.name}-{f.size}"


files = {file_key(f): f for f in uploaded}

# results: file key -> dict (kept in this browser session only; history is in the DB)
results = st.session_state.setdefault("results", {})
for k in list(results):
    if k not in files:
        del results[k]

if not files:
    st.info("Upload one or more blueberry plant photos to begin. "
            "Results are saved to **History** automatically.")
    st.stop()

# ============================================================
# ANALYSE NEW FILES (once per file)
# ============================================================
pending = [(k, f) for k, f in files.items() if k not in results]

if pending:
    overall = st.progress(0.0, text="Starting...") if len(pending) > 1 else None
    tile_bar = st.progress(0.0, text="Preparing...")
    model, is_ov = load_yolo_model()
    actor = current_actor()

    for i, (key, f) in enumerate(pending):
        if overall:
            overall.progress(i / len(pending), text=f"Image {i + 1} of {len(pending)}: {f.name}")
        try:
            image_bgr = decode_upload(f.getvalue())
        except Image.DecompressionBombError:
            results[key] = {"name": f.name, "error": "too large to analyse - please upload a smaller image"}
            continue
        except Exception:
            log.exception("Could not decode upload %r", f.name)
            results[key] = {"name": f.name, "error": "could not be read as an image"}
            continue

        lock = inference_lock()
        if not lock.acquire(blocking=False):
            tile_bar.progress(0.0, text="Another analysis is running - waiting for your turn...")
            lock.acquire()
        started = time.time()
        try:
            raw = detect_raw(image_bgr, model, is_ov,
                             progress=lambda frac, text: tile_bar.progress(frac, text=text))
        except Exception:
            log.exception("Analysis failed for %r", f.name)
            results[key] = {"name": f.name, "error": "analysis failed"}
            continue
        finally:
            lock.release()
        seconds = time.time() - started

        h, w = image_bgr.shape[:2]
        disp_bgr, disp_factor = make_display(image_bgr)
        preview, preview_scale = encode_preview(image_bgr)
        try:
            analysis_id = analyses.save(actor, f.name, w, h, seconds, raw, preview, preview_scale)
        except Exception:
            log.exception("Could not save analysis for %r", f.name)
            analysis_id = None

        results[key] = {
            "name": f.name,
            "width": w,
            "height": h,
            "raw": raw,
            "disp_bgr": disp_bgr,
            "disp_factor": disp_factor,
            "orig_b64": to_b64_jpeg(disp_bgr),
            "analysis_id": analysis_id,
        }

    if overall:
        overall.empty()
    tile_bar.empty()

ok = [(k, results[k]) for k in files if k in results and "error" not in results[k]]
failed = [results[k] for k in files if k in results and "error" in results[k]]

for r in failed:
    st.warning(f"**{r['name']}** {r['error']}.")

if not ok:
    st.stop()

if any(r.get("analysis_id") is None for _, r in ok):
    st.caption("⚠️ Some results could not be saved to your history.")


# ============================================================
# COUNTS
# ============================================================
def counts(r):
    _, labels = filter_dets(r["raw"], conf)
    g, m = int((labels == 0).sum()), int((labels == 1).sum())
    return g, m


table = pd.DataFrame(
    [{"Image": r["name"], "Immature": g, "Mature": m, "Total": g + m}
     for _, r in ok for g, m in [counts(r)]]
)

st.divider()
st.subheader(f"🫐 Blueberry count · confidence ≥ {conf:.2f}")

c1, c2, c3, c4 = st.columns(4)
c1.metric("Images", len(ok))
c2.metric("🟢 Immature", int(table["Immature"].sum()))
c3.metric("🔴 Mature", int(table["Mature"].sum()))
c4.metric("Total berries", int(table["Total"].sum()))

if len(ok) > 1:
    st.dataframe(table, hide_index=True, width="stretch")


# ============================================================
# DOWNLOADS (built only when clicked)
# ============================================================
def build_zip() -> bytes:
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("counts.csv", table.assign(Confidence=round(conf, 2)).to_csv(index=False))
        for key, r in ok:
            stem = os.path.splitext(r["name"])[0]
            full = decode_upload(files[key].getvalue())   # full resolution, re-read from the upload
            boxes, labels = filter_dets(r["raw"], conf)
            annotated = draw_detections(full, boxes, labels, 1.0)
            ok_a, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 92])
            zf.writestr(f"{stem}_detected_conf{conf:.2f}.jpg", buf.tobytes(), zipfile.ZIP_STORED)
            if len(ok) == 1:
                ok_o, buf_o = cv2.imencode(".jpg", full, [cv2.IMWRITE_JPEG_QUALITY, 92])
                zf.writestr(f"{stem}_original.jpg", buf_o.tobytes(), zipfile.ZIP_STORED)
    return zbuf.getvalue()


stamp = time.strftime("%Y%m%d-%H%M")
d1, d2, _ = st.columns([1, 1, 2])
d1.download_button(
    "⬇️ Counts (CSV)", table.assign(Confidence=round(conf, 2)).to_csv(index=False).encode("utf-8"),
    file_name=f"blueberry_counts_{stamp}.csv", mime="text/csv", width="stretch",
)
d2.download_button(
    "⬇️ Annotated images (ZIP)", build_zip,
    file_name=f"blueberry_detection_{stamp}.zip", mime="application/zip", width="stretch",
    help="Full-resolution images with detection boxes, plus counts.csv.",
)

# ============================================================
# VIEWER
# ============================================================
st.divider()
st.subheader("🔍 Image viewer")

if len(ok) > 1:
    names = {k: f"{r['name']}" for k, r in ok}
    sel = st.selectbox("Image", list(names), format_func=names.get)
    r = results[sel]
else:
    r = ok[0][1]

boxes, labels = filter_dets(r["raw"], conf)
disp_annotated = draw_detections(r["disp_bgr"], boxes, labels, r["disp_factor"])
dh, dw = r["disp_bgr"].shape[:2]

st.caption("Use the slider below the images to zoom; drag to pan; double-click to reset.")
render_viewer(r["orig_b64"], to_b64_jpeg(disp_annotated), dh, dw, conf)
