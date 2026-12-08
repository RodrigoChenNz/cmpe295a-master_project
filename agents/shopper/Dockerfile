# The shopper agent in a container, so a teammate or a booth visitor needs only
# Docker and an Anthropic key:
#   docker build -f agents/shopper/Dockerfile -t shelfiq-shopper .
#   docker run -it --rm -e ANTHROPIC_API_KEY -e SHELFIQ_STORE_URL=http://192.168.x.y:8000 \
#     -e COMPETITORS_URL=http://192.168.x.y:8100 shelfiq-shopper
# On the booth laptop itself: python tools/dev.py shopper (compose profile "shopper").
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONIOENCODING=utf-8
WORKDIR /srv
COPY agents/shopper/requirements.txt ./agents/shopper/requirements.txt
RUN pip install --no-cache-dir --timeout 120 --retries 6 -r agents/shopper/requirements.txt
COPY agents ./agents
RUN useradd --no-create-home --shell /usr/sbin/nologin shopper
USER shopper
ENTRYPOINT ["python", "-m", "agents.shopper"]
