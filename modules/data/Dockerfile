FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONUTF8=1 \
    DOCUMENTS_DIR=/app/documents CONTRACTS_DIR=/app/contracts

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pipeline/ pipeline/
COPY contracts/ contracts/
COPY documents/ documents/

RUN useradd --uid 10001 --create-home pipeline
USER 10001

EXPOSE 28116
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:28116/health', timeout=3)"

CMD ["python", "-m", "pipeline.app"]
