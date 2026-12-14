import os
import json
from pathlib import Path
import streamlit as st
import zstandard as zstd
import lz4.frame

DATA_DIR = Path("/data")

st.set_page_config(page_title="Log Compression Dashboard", layout="wide")
st.title("📦 Log Compression Dashboard")

if not DATA_DIR.exists():
    st.warning("Data directory not found.")
    st.stop()

dates = sorted([p.name for p in DATA_DIR.iterdir() if p.is_dir()])
if not dates:
    st.info("No compressed data yet. Waiting for worker to flush chunks…")
    st.stop()

col1, col2 = st.columns([1, 2], gap="large")

with col1:
    st.subheader("Partitions (by date)")
    selected = st.selectbox("Choose date", dates, index=len(dates) - 1)

    # summarize selected date
    ddir = DATA_DIR / selected
    chunks = sorted([p for p in ddir.glob("*.*") if p.suffix in [".zst", ".lz4", ".huff"]])
    idx_file = ddir / "index.jsonl"

    total_bytes = sum(p.stat().st_size for p in chunks)
    total_lines = 0
    available_tags = set()

    if idx_file.exists():
        with idx_file.open("r", encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                    total_lines += row.get("lines", 0)
                    available_tags.update(row.get("tags", {}).keys())
                except:
                    pass

    st.metric("Chunks", len(chunks))
    st.metric("Compressed Size (MB)", f"{total_bytes/1024/1024:.2f}")
    st.metric("Lines (indexed)", f"{total_lines}")

    # let user pick tags
    if available_tags:
        selected_tags = st.multiselect("Select tags", sorted(available_tags))
    else:
        selected_tags = []

def decompress_chunk(chunk_path, codec):
    with open(chunk_path, "rb") as cf:
        data = cf.read()
        if codec == "zstd":
            dctx = zstd.ZstdDecompressor()
            text = dctx.decompress(data).decode("utf-8", errors="replace")
        elif codec == "lz4":
            text = lz4.frame.decompress(data).decode("utf-8", errors="replace")
        elif codec == "huff":
            # Placeholder: use zstd for now, replace with real Huffman/RLE if needed
            dctx = zstd.ZstdDecompressor()
            text = dctx.decompress(data).decode("utf-8", errors="replace")
        else:
            text = data.decode("utf-8", errors="replace")
    return text.strip().splitlines()

with col2:
    st.subheader("Quick Peek by Tag")
    n = st.slider("Lines to show", min_value=10, max_value=500, value=100, step=10)

    if not selected_tags:
        st.info("Pick one or more tags from the left panel.")
    elif not idx_file.exists():
        st.info("No index file found for this date.")
    else:
        out_lines = []

        # read all index entries for the selected date
        with idx_file.open("r", encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except:
                    continue
                chunk_file = ddir / row["chunk"]
                if not chunk_file.exists():
                    continue

                codec = row.get("codec", "zstd")
                tags_index = row.get("tags", {})
                wanted_lines = set()
                for t in selected_tags:
                    wanted_lines.update(tags_index.get(t, []))

                if not wanted_lines:
                    continue

                lines = decompress_chunk(chunk_file, codec)

                for i in sorted(wanted_lines):
                    if i < len(lines):
                        out_lines.append(lines[i])

        if out_lines:
            st.code("\n".join(out_lines[-n:]), language="text")
        else:
            st.info("No lines found for the selected tags.")
