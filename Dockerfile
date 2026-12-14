FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
COPY web/cloud-requirements.txt web/
RUN python -m pip install --no-cache-dir --only-binary=:all: -r web/cloud-requirements.txt
COPY src/analysis/*.py src/analysis/
COPY src/dt-api/*.py src/dt-api/
RUN python src/dt-api/build_snapshot.py src/dt-api/snapshots/synthetic_v1
COPY web/ web/
ENV WIFI_SENSE_APK=/app/web/WiFiSense.apk
# Bootstrap sets ownership on the mounted subdirectory, then drops to uid 10001.
CMD ["python", "web/cloud.py"]
