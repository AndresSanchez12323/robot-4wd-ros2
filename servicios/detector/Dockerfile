FROM python:3.12-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir torch==2.5.1 torchvision==0.20.1 --index-url https://download.pytorch.org/whl/cu124
RUN pip install --no-cache-dir ultralytics==8.3.40 git+https://github.com/ultralytics/CLIP.git
WORKDIR /app
ENV HOME=/app YOLO_CONFIG_DIR=/app/config PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1
# Pesos y codificador de texto (CLIP) dentro de la imagen: al arrancar no se descarga nada.
RUN mkdir -p /app/pesos /app/config && cd /app/pesos \
    && python -c "from ultralytics import YOLO; m = YOLO('yolov8l-worldv2.pt'); m.set_classes(['bottle'])" \
    && test -s /app/pesos/yolov8l-worldv2.pt \
    && chown -R nobody /app
COPY --chmod=0755 comun /app/comun
COPY --chmod=0755 detector /app/detector
USER nobody
EXPOSE 8080
CMD ["python3", "-u", "detector/app.py"]
