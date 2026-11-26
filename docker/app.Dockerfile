# Image unique de l'application PharmaSignal : API (FastAPI) et tableau de bord (Streamlit).
# Le service choisit sa commande dans docker-compose.yml.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONPATH=/app/src
WORKDIR /app

# 1) Dépendances d'abord : cette couche reste en cache tant que pyproject.toml ne change pas
COPY pyproject.toml README.md ./
COPY src/pharmasignal/__init__.py src/pharmasignal/__init__.py
RUN pip install -e ".[api,dashboard]"

# 2) Code ensuite (change souvent, couche légère)
COPY src ./src
COPY config ./config
COPY eval ./eval
COPY dashboard ./dashboard

# Sécurité : le conteneur ne tourne pas en root
RUN useradd --create-home --uid 1000 app
USER app

EXPOSE 8000 8501
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=4)" || exit 1
CMD ["uvicorn", "pharmasignal.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
