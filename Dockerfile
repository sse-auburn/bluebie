# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # Ultralytics writes its settings here; must be writable by the app user
    YOLO_CONFIG_DIR=/tmp/ultralytics \
    # never let ultralytics try to pip-install things at runtime
    YOLO_OFFLINE=1 \
    MPLCONFIGDIR=/tmp/matplotlib

# OpenCV runtime libraries (ultralytics may pull in the non-headless OpenCV)
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# CPU-only PyTorch first (the default PyPI wheel bundles CUDA and is ~5x larger)
RUN pip install torch==2.14.0 torchvision==0.29.0 \
        --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install -r requirements.txt

# Model + OpenVINO export (~2x faster on CPU, identical detections).
# Dynamic batch is required because tiles are sent 6 at a time.
COPY models ./models
RUN python -c "from ultralytics import YOLO; YOLO('models/best.pt').export(format='openvino', imgsz=640, half=False, dynamic=True, batch=6)" \
    && test -f models/best_openvino_model/best.xml

COPY .streamlit ./.streamlit
COPY assets ./assets
COPY bluebie ./bluebie
COPY views ./views
COPY app.py server.py manage.py ./

RUN useradd --create-home --uid 1000 appuser && chown -R appuser /app
USER appuser

# Shown in the footer, the admin dashboard and /healthz (set by deploys: git short SHA)
ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

EXPOSE 8501

# /healthz checks the database and the model, not just the web server
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8501/healthz', timeout=4).status == 200 else 1)"

CMD ["streamlit", "run", "server.py", "--server.address=0.0.0.0", "--server.port=8501"]
