import os
import re
import json
import time
import threading
from collections import defaultdict, deque
from datetime import datetime
from typing import Dict, List, Optional

import redis
import zstandard as zstd
import lz4.frame
from fastapi import FastAPI, Query
from fastapi.responses import PlainTextResponse, JSONResponse

# ---------------------- Config ----------------------
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
DATA_DIR = os.getenv("DATA_DIR", "/data")
BATCH_POP = int(os.getenv("BATCH_POP", "500"))       # pop up to N logs per Redis call
CHUNK_LINES = int(os.getenv("CHUNK_LINES", "2000"))  # flush per date when lines >= this
ZSTD_LEVEL = int(os.getenv("ZSTD_LEVEL", "10"))
ZSTD_THREADS = int(os.getenv("ZSTD_THREADS", "0"))   # 0 = auto
SLEEP_EMPTY_SEC = 0.5

os.makedirs(DATA_DIR, exist_ok=True)

r = redis.Redis(host=REDIS_HOST, port=6379, decode_responses=True)
app = FastAPI(title="LogLite Worker")

# Regex: "YYYY-MM-DD HH:MM:SS ..."
TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})")

# in-memory buffers per date -> list of lines
buffers: Dict[str, List[str]] = defaultdict(list)
# track last N lines per date for super-fast /peek without touching disk
tails: Dict[str, deque] = defaultdict(lambda: deque(maxlen=2000))

# Zstd compressor (threaded)
ZSTD = zstd.ZstdCompressor(level=ZSTD_LEVEL, threads=ZSTD_THREADS if ZSTD_THREADS >= 0 else 0)

def parse_date(line: str) -> str:
    m = TS_RE.match(line)
    if m:
        return m.group(1)  # YYYY-MM-DD
    # fallback bucket if no date found
    return datetime.utcnow().strftime("%Y-%m-%d")

def parse_ts(line: str) -> Optional[str]:
    m = TS_RE.match(line)
    if not m:
        return None
    return f"{m.group(1)} {m.group(2)}"

def date_dir(date_str: str) -> str:
    d = os.path.join(DATA_DIR, date_str)
    os.makedirs(d, exist_ok=True)
    return d

def index_path(date_str: str) -> str:
    return os.path.join(date_dir(date_str), "index.jsonl")

def choose_codec(tags):
    """
    Decide which codec to use based on tags.
    Returns: codec name as string.
    """
    # Priority: ERROR/CRITICAL → lz4, INFO/DEBUG → zstd, Telemetry → huff
    if any(t in tags for t in ["ERROR", "CRITICAL", "FATAL"]):
        return "lz4"
    if any(t in tags for t in ["INFO", "DEBUG", "TRACE"]):
        return "zstd"
    if any(t in tags for t in ["OK", "READY", "UNTAGGED"]):
        return "huff"
    return "zstd"  # default fallback

def compress_lines(lines, codec):
    data = ("\n".join(lines)).encode("utf-8")
    if codec == "lz4":
        return lz4.frame.compress(data)
    elif codec == "zstd":
        return ZSTD.compress(data)
    elif codec == "huff":
        # Placeholder: use zstd for now, replace with real Huffman/RLE if needed
        return zstd.ZstdCompressor(level=1).compress(data)
    else:
        raise ValueError(f"Unknown codec: {codec}")

def next_chunk_name(date_str: str, codec: str) -> str:
    ext = {"lz4": "lz4", "zstd": "zst", "huff": "huff"}.get(codec, "bin")
    return os.path.join(date_dir(date_str), f"chunk_{int(time.time() * 1000)}.{ext}")

def append_index(date_str: str, entry: dict) -> None:
    with open(index_path(date_str), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        
def extract_tags(line: str):
    """
    Extract tags from a log line.
    Supports formats:
      - [ERROR], [DB] etc.
      - Plain levels like ERROR, WARN, INFO, DEBUG, FATAL
    Returns a list of tags (or ["UNTAGGED"] if none found).
    """
    tag_pattern = re.compile(r"\[([A-Z]+)\]|(ERROR|WARN|INFO|DEBUG|TRACE|FATAL|CRITICAL)")
    matches = tag_pattern.findall(line)
    tags = [m[0] or m[1] for m in matches]
    return tags if tags else ["UNTAGGED"]

def flush_date_bucket(date_str: str) -> Optional[dict]:
    """Compress the buffered lines for a date into a single Zstd frame (chunk)."""
    lines = buffers.get(date_str, [])
    if not lines:
        return None

    # Group lines by codec
    codec_groups = defaultdict(list)
    tag_index = defaultdict(list)
    ts_values = []
    for i, line in enumerate(lines):
        tags = extract_tags(line)
        codec = choose_codec(tags)
        codec_groups[codec].append((i, line))
        for tag in tags:
            tag_index[tag].append(i)
        ts = parse_ts(line)
        if ts:
            ts_values.append(ts)

    start_ts = ts_values[0] if ts_values else None
    end_ts = ts_values[-1] if ts_values else None

    entries = []
    for codec, group in codec_groups.items():
        idxs, group_lines = zip(*group)
        chunk_file = next_chunk_name(date_str, codec)
        comp = compress_lines(group_lines, codec)
        with open(chunk_file, "ab") as f:
            f.write(comp)
        entry = {
            "chunk": os.path.basename(chunk_file),
            "lines": len(group_lines),
            "uncompressed_bytes": sum(len(l.encode("utf-8")) for l in group_lines),
            "compressed_bytes": len(comp),
            "start_ts": start_ts,
            "end_ts": end_ts,
            "created_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
            "tags": {tag: [i for i in idxs if tag in extract_tags(lines[i])] for tag in tag_index},
            "codec": codec,
        }
        append_index(date_str, entry)
        entries.append(entry)

    buffers[date_str].clear()
    return entries

def worker_loop():
    print("[worker] started")
    while True:
        try:
            # Redis 6.2+ supports LPOP with count
            items = r.lpop("logs", BATCH_POP)
            if not items:
                time.sleep(SLEEP_EMPTY_SEC)
                continue
            if isinstance(items, str):
                items = [items]

            # distribute lines into date buckets, maintain in-memory tails
            for line in items:
                d = parse_date(line)
                buffers[d].append(line)
                tails[d].append(line)
                # flush if bucket reached threshold
                if len(buffers[d]) >= CHUNK_LINES:
                    entries = flush_date_bucket(d)
                    if entries:
                        for entry in entries:
                            print(f"[worker] flushed {d} -> {entry['chunk']} ({entry['lines']} lines, codec={entry['codec']})")

        except Exception as e:
            print(f"[worker] error: {e}")
            time.sleep(1.0)  # avoid tight error loop

# ---------------------- API ----------------------

@app.on_event("startup")
def on_startup():
    threading.Thread(target=worker_loop, daemon=True).start()
    print("[api] startup complete")

@app.get("/status")
def status():
    # summarize data dir
    dates = []
    for name in sorted(os.listdir(DATA_DIR)):
        p = os.path.join(DATA_DIR, name)
        if not os.path.isdir(p):
            continue
        chunks = [f for f in os.listdir(p) if f.endswith(".zst")]
        total_size = sum(os.path.getsize(os.path.join(p, f)) for f in chunks)
        # sum line counts from index
        total_lines = 0
        idx_path = os.path.join(p, "index.jsonl")
        if os.path.exists(idx_path):
            with open(idx_path, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        total_lines += json.loads(line).get("lines", 0)
                    except:
                        pass
        dates.append({
            "date": name,
            "chunks": len(chunks),
            "compressed_bytes": total_size,
            "lines": total_lines
        })
    return {"dates": dates, "buffers": {d: len(buf) for d, buf in buffers.items()}}

@app.get("/flush")
def flush_all():
    """Force flush all date buckets immediately."""
    out = {}
    for d in list(buffers.keys()):
        entry = flush_date_bucket(d)
        if entry:
            out[d] = entry
    return out

@app.get("/peek", response_class=PlainTextResponse)
def peek(date: str = Query(..., description="YYYY-MM-DD"), lines: int = 100):
    """
    Return the last N lines for a date without scanning the whole dataset.
    Uses in-memory tail if available; if empty, reads the last chunk for that date.
    """
    # Preference: in-memory tail first
    in_mem = list(tails.get(date, []))
    if in_mem:
        return "\n".join(in_mem[-lines:])

    # Fallback: decompress the newest chunk only
    ddir = date_dir(date)
    chunks = sorted([f for f in os.listdir(ddir) if f.endswith(".zst")])
    if not chunks:
        return ""
    last = os.path.join(ddir, chunks[-1])

    with open(last, "rb") as f:
        data = f.read()
    dctx = zstd.ZstdDecompressor()
    text = dctx.decompress(data).decode("utf-8", errors="replace")
    return "\n".join(text.strip().splitlines()[-lines:])

@app.get("/range", response_class=PlainTextResponse)
def read_range(
    date: str = Query(..., description="YYYY-MM-DD"),
    start: Optional[str] = Query(None, description="YYYY-MM-DD HH:MM:SS"),
    end: Optional[str] = Query(None, description="YYYY-MM-DD HH:MM:SS"),
):
    """
    Return lines for a date between [start, end] timestamps by reading only relevant chunks.
    """
    idx_file = index_path(date)
    if not os.path.exists(idx_file):
        return ""

    # Find chunks overlapping the requested range
    targets = []
    with open(idx_file, "r", encoding="utf-8") as f:
        for line in f:
            try:
                row = json.loads(line)
            except:
                continue
            if not start and not end:
                targets.append(row["chunk"])
                continue
            s = row.get("start_ts")
            e = row.get("end_ts")
            if not s and not e:
                continue
            # naive overlap check
            if (not end or (s and s <= end)) and (not start or (e and e >= start)):
                targets.append(row["chunk"])

    out_lines = []
    dctx = zstd.ZstdDecompressor()
    for chunk in targets:
        p = os.path.join(date_dir(date), chunk)
        with open(p, "rb") as f:
            text = dctx.decompress(f.read()).decode("utf-8", errors="replace")
        for ln in text.splitlines():
            ts = parse_ts(ln)
            if (not start or (ts and ts >= start)) and (not end or (ts and ts <= end)):
                out_lines.append(ln)

    return "\n".join(out_lines)
