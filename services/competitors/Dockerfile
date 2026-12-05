FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
RUN pip install --no-cache-dir fastapi==0.162.0 uvicorn==0.54.0 asyncpg==0.32.0
COPY retail ./retail
COPY services/competitors/app.py ./app.py
RUN useradd --no-create-home --shell /usr/sbin/nologin shelfiq
USER shelfiq
EXPOSE 8100
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=4 CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8100/health', timeout=4)"
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8100"]
