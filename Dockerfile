# Oustal v3 core image. Apps are installed at run time into the /data volume by the store; the image also ships the
# packaged archives of the first-party apps (tasks, notes, calendar, daily, meals, trips), built from apps/ here, which a fresh install
# installs by itself (OUSTAL_BUNDLED_DIR) and the store offers as updates when they are newer than the installed ones.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Paris
RUN apt-get update && apt-get install -y --no-install-recommends tzdata ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY oustal oustal
COPY oustal_sdk oustal_sdk
COPY apps /tmp/build/apps
COPY tools /tmp/build/tools
RUN cd /tmp/build && for app in tasks notes calendar daily meals trips domus; do \
      PYTHONPATH=/srv python tools/oustal_apps.py check apps/$app \
      && PYTHONPATH=/srv python tools/oustal_apps.py publish apps/$app --registry-dir /opt/oustal/bundled || exit 1; \
    done && rm -rf /tmp/build && find /srv -name __pycache__ -prune -exec rm -rf {} +
ENV OUSTAL_BUNDLED_DIR=/opt/oustal/bundled
# /data belongs to the application user: a named volume mounted there inherits it.
RUN groupadd -g 10001 oustal && useradd -u 10001 -g 10001 -d /data -s /usr/sbin/nologin oustal \
    && mkdir -p /data && chown oustal:oustal /data
USER oustal
ENV OUSTAL_DATA=/data
ARG GIT_SHA=dev
ENV OUSTAL_BUILD=$GIT_SHA
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=3)" || exit 1
CMD ["uvicorn", "--factory", "oustal.main:factory", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*"]
