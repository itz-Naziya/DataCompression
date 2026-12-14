import redis
import os
import time

r = redis.Redis(host=os.getenv("REDIS_HOST", "localhost"), port=6379, decode_responses=True)

def feed_logs(file_path, delay=0):
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r.rpush("logs", line)  # push log line into Redis list
            print(f"Pushed: {line[:50]}...")  # preview
            if delay > 0:
                time.sleep(delay)  # simulate real-time arrival

if __name__ == "__main__":
    feed_logs("logs/test.log", delay=0)  # set delay=1 to simulate 1 log per sec
