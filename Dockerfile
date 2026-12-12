FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENV SOGO_INTERNAL_ORIGIN=http://127.0.0.1:20000
ENV ATTACHMENT_DEBUG_NOTICE=0
ENV UPLOAD_MAX_BYTES=104857600
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home app
COPY backend ./backend
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "backend.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--no-proxy-headers"]
