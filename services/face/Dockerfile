# Models are baked into the image (pipeline doc: no download at cold start).
# numpy<2 pin: insightface's compiled ABI must match onnxruntime, same
# constraint as veritas-ocr's requirements.docker.txt.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Bake buffalo_l at build time; FACE_MODEL_ROOT points here.
RUN python -c "from insightface.app import FaceAnalysis; FaceAnalysis(name='buffalo_l', root='/models')" || true
COPY app ./app
ENV FACE_MODEL_ROOT=/models OMP_NUM_THREADS=4 PORT=8080
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT}
