# Image de la version en ligne (Hugging Face Spaces : 2 processeurs, 16 Go de mémoire, utilisateur 1000)
FROM python:3.12-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 libegl1 libgles2 \
 && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 user
USER user
WORKDIR /home/user/app
ENV PATH=/home/user/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/home/user/.cache/huggingface

# PyTorch sans GPU d'abord : évite plusieurs Go de bibliothèques CUDA inutiles
RUN pip install --no-cache-dir --user torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cpu
COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# Modèles intégrés à l'image : le disque de l'hébergeur est vidé à chaque redémarrage
COPY --chown=user scripts/telecharger_modeles.py scripts/
RUN python scripts/telecharger_modeles.py
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')"

COPY --chown=user app app

# Le code d'accès (LECTURE_LABIALE_CODE) est un secret à définir chez l'hébergeur, jamais ici.
ENV LECTURE_LABIALE_HOST=0.0.0.0 \
    LECTURE_LABIALE_PORT=7860 \
    LECTURE_LABIALE_DATA=/tmp/analyses \
    LECTURE_LABIALE_EN_LIGNE=1 \
    LECTURE_LABIALE_RETENTION_MIN=60 \
    LECTURE_LABIALE_MAX_MO=200 \
    LECTURE_LABIALE_MAX_S=120 \
    LECTURE_LABIALE_FILE_MAX=5 \
    OMP_NUM_THREADS=2
EXPOSE 7860
# Sans code d'accès, le conteneur refuse de démarrer plutôt que d'être ouvert à tous.
CMD ["sh", "-c", ": \"${LECTURE_LABIALE_CODE:?Secret LECTURE_LABIALE_CODE manquant}\"; exec python app/server.py"]
