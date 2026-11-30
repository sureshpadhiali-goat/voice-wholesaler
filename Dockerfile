FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV PORT=8000 DB_PATH=/data/wholesaler.db
EXPOSE 8000
CMD ["sh", "-c", "mkdir -p /data && uvicorn server:app --host 0.0.0.0 --port ${PORT}"]
