FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY llmops ./llmops
RUN pip install --no-cache-dir . && useradd -r -u 10001 portal && mkdir -p /data && chown portal /data
USER portal
EXPOSE 8080
CMD ["uvicorn", "--factory", "llmops.portal:app_factory", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
