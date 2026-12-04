FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OPEN_SITES_DATA_DIR=/data

RUN useradd --uid 1000 --create-home app && mkdir /data && chown app:app /data

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ ./app/

USER app
VOLUME /data
# 8000: API, index, all sites (private) · 8001: share links only (for tunnels)
EXPOSE 8000 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)" || exit 1

CMD ["python", "-m", "app.serve"]
