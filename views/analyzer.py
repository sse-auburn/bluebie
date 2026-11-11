"""Blueberry analysis page (upload -> detect -> view, count, download)."""

import io
import logging
import os
import time

import streamlit as st
from PIL import Image, ImageOps

from bluebie import auth
from bluebie.detection import (
    CONF_FLOOR, DEVICE, build_zip, detect_raw, draw_detections, filter_dets,
    inference_lock, load_yolo_model, make_display, pil_to_bgr,
    resize_for_analysis, to_b64_jpeg,
)
from bluebie.ui import current_actor, page_header
from bluebie.viewer import render_viewer

log = logging.getLogger("bluebie.analyzer")

page_header("AI-based blueberry detection and maturity assessment")

# ============================================================
# SIDEBAR
# ============================================================
with st.sidebar:

    st.write("**Deep Learning model trained to detect Blueberries based on maturity:**")
    st.write("YOLO11l")

    st.divider()

    st.write(f"Inference running on `{DEVICE}`")

    st.subheader("🎚️ Detection settings")

    conf = st.slider(
        "Adjust detection confidence threshold",
        min_value=CONF_FLOOR,
        max_value=0.95,
        value=0.40,
        step=0.05,
        help=(
            "Only blueberries detected with at least this confidence are "
            "shown and counted. Lower = more detections (more false "
            "positives), higher = fewer but surer detections. Changing it "
            "is instant - the model is not re-run."
        )
    )

# ============================================================
# IMAGE UPLOAD
# ============================================================
st.header("📷 Upload Blueberry Image")
st.write(
    "Upload an image of a blueberry plant to detect immature and mature "
    "blueberries."
)

uploaded_file = st.file_uploader(
    "Choose an original blueberry plant image",
    type=["jpg", "jpeg", "png"]
)

# ============================================================
# MAIN APPLICATION
# ============================================================
if uploaded_file is None:

    for _k in ("upload_id", "src_pil", "detection", "zip", "analyzed_id"):
        st.session_state.pop(_k, None)

    st.info(
        "Upload an original blueberry plant image "
        "to begin the analysis."
    )
else:

    upload_id = (
        getattr(uploaded_file, "file_id", None)
        or f"{uploaded_file.name}-{uploaded_file.size}"
    )

    # New upload -> reset everything and decode the image once
    if st.session_state.get("upload_id") != upload_id:

        st.session_state["upload_id"] = upload_id

        for _k in ("detection", "zip"):
            st.session_state.pop(_k, None)

        try:
            pil = Image.open(io.BytesIO(uploaded_file.getvalue()))
            pil = ImageOps.exif_transpose(pil).convert("RGB")
            st.session_state["src_pil"] = pil
        except Image.DecompressionBombError:
            st.session_state.pop("src_pil", None)
            st.error("This image is too large to analyse. Please upload a smaller image.")
        except Exception:
            log.exception("Could not decode upload %r", uploaded_file.name)
            st.session_state.pop("src_pil", None)
            st.error("Could not read uploaded image.")

    src_pil = st.session_state.get("src_pil")

    # --------------------------------------------------------
    # STAGE 1 (runs ONCE per uploaded image, automatically):
    # YOLO detection at the confidence floor -> stored raw detections
    # --------------------------------------------------------

    if src_pil is not None and st.session_state.get("analyzed_id") != upload_id:

        st.session_state["analyzed_id"] = upload_id

        st.session_state["analysis_id"] = (
            st.session_state.get("analysis_id", 0) + 1
        )
        st.session_state.pop("detection", None)
        st.session_state.pop("zip", None)

        try:

            with st.spinner("Loading AI models..."):

                yolo_model, is_ov = load_yolo_model()

            original_bgr = resize_for_analysis(pil_to_bgr(src_pil))

            lock = inference_lock()

            if not lock.acquire(blocking=False):
                with st.spinner("Another analysis is running - waiting for your turn..."):
                    lock.acquire()

            started = time.time()
            try:
                with st.spinner(
                    "Detecting immature and mature blueberries "
                ):

                    raw = detect_raw(original_bgr, yolo_model, is_ov)
            finally:
                lock.release()

            h, w = original_bgr.shape[:2]
            auth.record_event(
                "analysis", current_actor(), uploaded_file.name,
                f"{w}x{h}px, {len(raw['scores'])} raw detections, {time.time() - started:.1f}s",
            )

            with st.spinner("Preparing viewer..."):

                disp_bgr, disp_factor = make_display(original_bgr)

                orig_b64 = to_b64_jpeg(disp_bgr)

            st.session_state["detection"] = {
                "name": uploaded_file.name,
                "image_bgr": original_bgr,   # image used everywhere
                "disp_bgr": disp_bgr,
                "disp_factor": disp_factor,
                "orig_b64": orig_b64,
                "raw": raw,
            }

        except Exception:

            log.exception("Analysis failed for %r", uploaded_file.name)

            st.error("An error occurred during image analysis.")

    detection = st.session_state.get("detection")

    if detection is not None:

        st.divider()

        # ----------------------------------------------------
        # Apply the confidence slider (instant filter + redraw)
        # ----------------------------------------------------

        boxes, labels = filter_dets(detection["raw"], conf)

        n_green = int((labels == 0).sum())
        n_ripe = int((labels == 1).sum())
        n_total = n_green + n_ripe

        disp_annotated = draw_detections(
            detection["disp_bgr"],
            boxes,
            labels,
            detection["disp_factor"]
        )

        det_b64 = to_b64_jpeg(disp_annotated)

        # ----------------------------------------------------
        # Visualization: Original | Detections (side by side)
        # ----------------------------------------------------

        st.subheader("🔍 Image Analysis")

        st.caption(
            "Adjust the confidence threshold for the blueberry detection "
            "model in the sidebar. Use the slide bar below the images to "
            "zoom in and out."
        )

        dh, dw = detection["disp_bgr"].shape[:2]

        render_viewer(
            detection["orig_b64"],
            det_b64,
            dh, dw,
            conf
        )

        # ----------------------------------------------------
        # Blueberry detection counts
        # ----------------------------------------------------

        st.subheader("🫐 Blueberry Detection Count")

        col1, col2, col3 = st.columns(3)

        with col1:
            st.metric("🟢 Immature Blueberries", n_green)

        with col2:
            st.metric("🔴 Mature Blueberries", n_ripe)

        with col3:
            st.metric("🫐 Total Blueberries", n_total)

        # ----------------------------------------------------
        # Download ZIP (analysed image + detection image)
        # ----------------------------------------------------

        zip_key = (
            st.session_state.get("analysis_id", 0),
            round(float(conf), 2)
        )

        cached_zip = st.session_state.get("zip")

        if cached_zip is None or cached_zip[0] != zip_key:

            with st.spinner("Preparing download..."):

                zip_bytes = build_zip(detection, boxes, labels, conf)

            st.session_state["zip"] = (zip_key, zip_bytes)

        else:

            zip_bytes = cached_zip[1]

        stem = os.path.splitext(detection["name"])[0]

        st.download_button(
            "⬇️ Download original + detection images (ZIP)",
            data=zip_bytes,
            file_name=f"{stem}_blueberry_detection.zip",
            mime="application/zip"
        )
