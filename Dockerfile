# Example image. Do not bake passwords, authorization codes, or the master key into the image.
# 示例镜像。不要把口令、授权码或主密钥打进镜像。

FROM python:3.11-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin inkpost \
    && mkdir -p /data \
    && chown inkpost:inkpost /data \
    && chmod 700 /data

# Set INKPOST_PUBLIC_URL (for example https://mail.example.com) when a reverse
# proxy publishes the MCP port. Leave it unset to keep manual Bearer tokens only.
ENV INKPOST_DATA_DIR=/data \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER inkpost:inkpost
VOLUME ["/data"]
EXPOSE 8080 8000

# First start writes /data/master.key with mode 600 when no master-key file is set.
# A bind mount over /data must be writable by uid 10001.
CMD ["inkpost", "up", "--host", "0.0.0.0", "--port", "8000", "--console-host", "0.0.0.0", "--console-port", "8080"]
