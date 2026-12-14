FROM python:3.10-slim
WORKDIR /app
COPY feed_logs.py .
RUN pip install redis
CMD ["python", "feed_logs.py"]
