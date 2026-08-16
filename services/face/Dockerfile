# Multi-stage: insightface compiles C++ at install, so build in the full
# image and ship only site-packages into slim (same fix as veritas-ocr's
# requirements.docker.txt era). Models are baked at build time — no download
# at cold start (pipeline doc). numpy<2 pin: insightface ABI vs onnxruntime.
FROM python:3.12 AS build
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt
RUN PYTHONPATH=/install/lib/python3.12/site-packages \
    python -c "from insightface.app import FaceAnalysis; FaceAnalysis(name='buffalo_l', root='/models', providers=['CPUExecutionProvider'])"

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY --from=build /install /usr/local
COPY --from=build /models /models
COPY app ./app
ENV FACE_MODEL_ROOT=/models OMP_NUM_THREADS=4 PORT=8080
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT}
