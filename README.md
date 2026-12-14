# LogLite

**Hybrid Lossless Compression Tool for Real-Time Logs with Priority Handling**

LogLite is a research-oriented log processing and compression project that combines Redis-based buffering, a FastAPI processing service, adaptive codec selection, lightweight JSONL metadata indexing, and a Streamlit dashboard for exploring compressed logs.

> **Project status:** Prototype / research implementation. Some planned capabilities described in the research paper may not yet be fully implemented. See [Implementation notes](#implementation-notes).

## Overview

Modern applications generate large volumes of operational logs. Storing and searching these logs can increase storage requirements and make investigation slower.

LogLite explores an integrated workflow for:

- Buffering incoming logs with Redis.
- Processing log batches in a FastAPI service.
- Selecting a compression codec according to extracted log tags.
- Writing compressed chunks into date-based partitions.
- Recording chunk metadata in JSON Lines (`index.jsonl`) files.
- Exploring partitions and filtering indexed log lines through Streamlit.
- Running components locally using Docker Compose.

## Architecture

```mermaid
flowchart TD
    A[Log Sources / Fluent Bit / Test Feed] --> B[Redis Queue]
    B --> C[FastAPI Worker]
    C --> D[Parse Timestamp and Tags]
    D --> E{Codec Selection}
    E -->|ERROR / CRITICAL| F[LZ4]
    E -->|INFO / DEBUG| G[Zstandard]
    E -->|Repeated / OK tags| H[Huffman placeholder]
    F --> I[Date-partitioned Compressed Chunks]
    G --> I
    H --> I
    I --> J[JSONL Metadata Index]
    I --> K[FastAPI Retrieval APIs]
    J --> K
    K --> L[Streamlit Dashboard]
```

## Features

- **Redis buffering:** Queues incoming log lines before processing.
- **Tag extraction:** Recognizes bracketed tags and common severity labels.
- **Priority-oriented codec routing:** Routes critical/error logs to LZ4 and general informational logs to Zstandard according to the current tag-selection rules.
- **Date partitioning:** Organizes compressed output by date.
- **Metadata index:** Stores chunk names, codec, line count, sizes, timestamps, and tag-to-line mappings in JSONL.
- **FastAPI endpoints:** Includes status, forced flush, preview, and time-range retrieval endpoints in the current worker implementation.
- **Streamlit exploration:** Displays date partitions, chunk counts, compressed size, indexed line totals, and tag-filtered log previews.
- **Containerized development:** Docker Compose configuration is included for running the services together.

## Technology Stack

| Component | Technology |
|---|---|
| Language | Python |
| Queue / buffering | Redis |
| API and worker | FastAPI |
| Dashboard | Streamlit |
| Compression | Zstandard (`zstd`), LZ4 |
| Metadata | JSONL |
| Container orchestration | Docker Compose |
| Log forwarding configuration | Fluent Bit |

## Repository Layout

The exact layout may vary as the project evolves. A typical layout is:

```text
LogLite/
├── fastapi/              # API and compression worker
├── streamlit/            # Dashboard
├── feed_logs/             # Log-feed utility
├── sample_logs/            # Small, sanitized sample inputs
├── tests/                 # Automated tests
├── compressed/             # Generated output (not committed)
├── logs/                   # Local/generated logs (not committed)
├── docker-compose.yml
├── fluent-bit.conf
├── requirements.txt
├── .gitignore
└── README.md
```

## Getting Started

### Prerequisites

- Python 3.9+
- Docker Desktop and Docker Compose (recommended)
- Redis (if running services outside Docker)

### Run with Docker Compose

1. Clone the repository:

   ```bash
   git clone https://github.com/<your-username>/LogLite.git
   cd LogLite
   ```

2. Start the services:

   ```bash
   docker compose up --build
   ```

3. Open the services (if these ports are mapped in your Compose file):

   - FastAPI: http://localhost:8000
   - API documentation: http://localhost:8000/docs
   - Streamlit: http://localhost:8501

> Check your `docker-compose.yml` for the actual service names and port mappings.

### Run locally

1. Create and activate a virtual environment:

   **Windows**
   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   ```

   **macOS / Linux**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Start Redis and configure the environment variables used by the worker:

   ```bash
   REDIS_HOST=localhost
   DATA_DIR=./data
   ```

   On Windows PowerShell, set them with:

   ```powershell
   $env:REDIS_HOST="localhost"
   $env:DATA_DIR="./data"
   ```

4. Start the FastAPI application using the module/file path in your repository. For example:

   ```bash
   uvicorn fastapi.main:app --host 0.0.0.0 --port 8000
   ```

5. Launch the dashboard using its actual script path:

   ```bash
   streamlit run streamlit/dashboard.py
   ```

> Adjust the module and dashboard paths to match your checked-in filenames.

## Log Ingestion

The log feeder reads a text file line by line and pushes non-empty lines into the Redis list named `logs`.

Example:

```python
feed_logs("sample_logs/sample.log", delay=0)
```

Set a positive delay to simulate logs arriving over time.

## Current API

The current worker code provides the following endpoints:

| Endpoint | Purpose |
|---|---|
| `GET /status` | Reports date partitions, indexed line counts, Zstandard chunk counts/sizes, and in-memory buffer lengths. |
| `GET /flush` | Attempts to flush buffered date buckets to compressed chunks. |
| `GET /peek?date=YYYY-MM-DD&lines=100` | Returns a recent preview from the in-memory tail or the newest supported Zstandard chunk. |
| `GET /range?date=YYYY-MM-DD&start=...&end=...` | Retrieves log lines in a requested timestamp range using the JSONL index. |

Open `/docs` while the API is running for interactive API exploration.

## Dashboard

The Streamlit dashboard supports:

- Selecting a date partition.
- Viewing chunk count, compressed storage size, and indexed line count.
- Selecting tags/severities.
- Reading matching log lines from indexed chunks.

## Compression and Indexing

The worker currently applies tag-based codec routing:

| Tags detected | Selected codec |
|---|---|
| `ERROR`, `CRITICAL`, `FATAL` | LZ4 |
| `INFO`, `DEBUG`, `TRACE` | Zstandard |
| `OK`, `READY`, `UNTAGGED` | Huffman-labelled route (currently implemented using Zstandard as a placeholder) |
| Other / unmatched | Zstandard fallback |

Each date partition stores compressed chunk files and an `index.jsonl` metadata file. Index records include fields such as chunk filename, codec, number of lines, byte sizes, timestamps, and tag-to-line positions.

## Screenshots

Add screenshots of the running dashboard and architecture here. For example:

```markdown
![LogLite dashboard](docs/images/dashboard.png)
```

## Testing

If tests are included in the repository, run them with:

```bash
pytest
```

Add tests for codec round-trips, tag extraction, index consistency, date partitioning, API retrieval, and flush behavior as the implementation matures.

## Implementation Notes / Known Limitations

This repository is an evolving prototype. The implementation should be validated before relying on it for production or forensic use.

- The Huffman route is currently a placeholder using Zstandard; it is **not a true Huffman implementation**.
- Retrieval paths must dispatch decompression by the codec recorded in the index. The current range/preview logic may not correctly handle LZ4 or placeholder-coded chunks.
- Chunk grouping and tag-index line offsets should be verified together so the dashboard selects the intended lines after codec-based grouping.
- Flush behavior, chunk naming uniqueness, and crash-safe persistence should be tested under concurrent and high-volume ingestion.
- Benchmark figures in a paper or presentation should be reported only when reproduced with documented datasets, hardware, baselines, and repeatable measurement scripts. Do not treat proposed or illustrative values as verified results.

## Roadmap

- [ ] Implement codec-aware decompression for all stored chunk types.
- [ ] Replace the Huffman placeholder with a genuine lossless Huffman implementation, or clearly remove the codec claim.
- [ ] Add robust chunk identifiers and atomic writes.
- [ ] Improve index schema validation and offset consistency.
- [ ] Add timestamp, severity, and service filters with pagination.
- [ ] Add dashboard charts for volume, severity distribution, and compression ratio.
- [ ] Add automated correctness, performance, and load tests.
- [ ] Document reproducible benchmark datasets and methodology.
- [ ] Add retention and safe cleanup policies for old partitions.

## Research Context

LogLite is developed as a project on real-time log compression, retrieval, and visualization. Its research direction explores balancing compression efficiency and access speed through priority-aware codec routing and metadata-guided retrieval.

## Screenshots and Figures

The following figures are extracted from the project report.

### System architecture

![System architecture](docs/images/fig-01-architecture.png)

### Application workflows

![Application workflows](docs/images/fig-02-workflows.png)

### VS Code development and log ingestion

![VS Code development and log ingestion](docs/images/fig-03-vscode-development.png)

### Dashboard overview

![Dashboard overview](docs/images/fig-04-dashboard-overview.png)

### Filtered ERROR log exploration

![Filtered ERROR log exploration](docs/images/fig-05-filtered-error-logs.png)

### Project structure

![Project structure](docs/images/fig-06-project-structure.png)

### Docker container management

![Docker container management](docs/images/fig-07-docker-containers.png)

### Comparative evaluation chart

![Comparative evaluation chart](docs/images/fig-08-comparison.png)

