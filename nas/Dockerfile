# Collagen-Fotoarchiv für das NAS: analysiert Fotos ohne Oberfläche.
# Gebaut wird aus dem Hauptordner des Projekts (siehe docker-compose.yml).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    COLLAGEN_MODELLE=/models

# Abhängigkeiten ohne PySide6: auf dem NAS gibt es keine Oberfläche
RUN pip install "Pillow>=10.0" "pillow-heif>=0.16" "numpy>=1.24" \
                "opencv-python-headless>=4.8" "ImageHash>=4.3" "onnxruntime>=1.17"

# KI-Bewertung: CLIP-Bildmodell (351 MB, Prüfsumme wird kontrolliert)
COPY nas/fetch_model.py /tmp/fetch_model.py
RUN python /tmp/fetch_model.py /models/clip-vit-b-32-visual.onnx && rm /tmp/fetch_model.py

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-deps . && rm -rf /app/src

ENTRYPOINT ["python", "-m", "collagen"]
CMD ["archiv", "analysieren", "/fotos", "--wiederholen", "6h"]
