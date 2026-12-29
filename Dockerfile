FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
# JS runtime used by yt-dlp to solve YouTube challenges
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno
# Cloudflare WARP vositalari (WARP_ENABLE=1 bo'lsa ishlatiladi); yuklanmasa ham deploy to'xtamaydi
RUN python -c "import urllib.request as u, tarfile, os; \
u.urlretrieve('https://github.com/ViRb3/wgcf/releases/download/v2.2.30/wgcf_2.2.30_linux_amd64', '/usr/local/bin/wgcf'); \
u.urlretrieve('https://github.com/windtf/wireproxy/releases/download/v1.1.2/wireproxy_linux_amd64.tar.gz', '/tmp/w.tgz'); \
tarfile.open('/tmp/w.tgz').extract('wireproxy', '/usr/local/bin'); \
os.chmod('/usr/local/bin/wgcf', 0o755); os.chmod('/usr/local/bin/wireproxy', 0o755)" \
    || echo "WARP vositalari yuklanmadi"
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend backend
COPY frontend frontend
COPY run.py migrate_db.py ./
ENV PYTHONUNBUFFERED=1 PORT=10000 TRUST_PROXY=1
EXPOSE 10000
CMD ["python", "run.py"]
