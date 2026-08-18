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
# Passive PAD: MiniFASNet binary live/spoof head (Silent-Face lineage), ONNX
# export from hairymax/Face-AntiSpoofing, pinned by commit + sha256. Without
# this file the service falls back to detector confidence — which a printed
# photo maxes out — so the model is baked, never optional.
RUN python -c "import urllib.request, hashlib; \
    d = urllib.request.urlopen('https://raw.githubusercontent.com/hairymax/Face-AntiSpoofing/eed4e278d80e60c2c63ea8e480886266e566ec63/saved_models/AntiSpoofing_bin_1.5_128.onnx').read(); \
    assert hashlib.sha256(d).hexdigest() == 'a6c0553fab996a56962baeb0a49013a03c32b866999f6aea76936b6833929bda', 'pad.onnx checksum mismatch'; \
    open('/models/pad.onnx', 'wb').write(d)"

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY --from=build /install /usr/local
COPY --from=build /models /models
# Manifest telling pad_adapter how this ONNX wants its input (BGR, 1.5x crop)
# and which output class means "live" (index 0 for this export).
COPY pad.onnx.json /models/pad.onnx.json
COPY app ./app
ENV FACE_MODEL_ROOT=/models OMP_NUM_THREADS=4 PORT=8080
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT}
