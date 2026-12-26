# Multi AI Agent

A FastAPI and Streamlit application that answers questions using four sequential agents, optional document retrieval and optional Tavily web search. Each agent makes a separate Groq model call with a role-specific prompt and a validated JSON response.

## Run locally

Use Python 3.12. The commands below use PowerShell and uv.

```powershell
uv venv --python 3.12
uv pip install --require-hashes -r requirements.txt
uv pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

Set `GROQ_API_KEY` in `.env`. Set `TAVILY_API_KEY` to enable web search. For the sample documents, set `KNOWLEDGE_DIR=tests/corpus` and download the embedding model once.

```powershell
.venv/Scripts/python.exe -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='.models')"
.venv/Scripts/python.exe -m app.main
```

Open [Streamlit](http://127.0.0.1:8501) or [local API documentation](http://127.0.0.1:9999/docs). Enable **Search documents** and ask “How long do I have to send a purchase back?” Expand the citation to see its passage. Run details show the agent sequence, token usage and run ID.

## How a request works

1. **Planner** turns the question into up to four steps and a search query.
2. **Researcher** retrieves evidence, reranks candidates and selects up to four passages. With both search options off, it uses the conversation context.
3. **Writer** drafts an answer using the selected passages and their numbered citations.
4. **Reviewer** checks accuracy, relevance, safety and grounding. One rejection triggers a rewrite and a second review. A second rejection returns an error.

The application checks the input before calling providers, restricts tools to explicitly enabled sources, validates handoffs, and checks citation IDs against the selected evidence. Pattern checks catch common credential formats and prompt overrides. These checks and the model review can miss attacks or factual errors. Citation ID validation establishes that a passage exists. The reviewer judges whether it supports the claim.

The [gateway](app/core/gateway.py) handles Groq and Tavily calls, timeouts, bounded retries, token accounting and sanitized errors. The default models are GPT-OSS 20B and 120B. A compatible upstream gateway can be configured with `GROQ_BASE_URL`. It must support the same models, strict JSON schemas and usage reporting.

## Retrieval and caching

The [index](app/core/retrieval.py) loads UTF-8 Markdown and text files from one trusted directory at startup. Restart after changing documents. It supports 1 MB per file and 5,000 passages. All authorized callers share this corpus. Use a separate deployment for each access boundary.

- Split text into overlapping passages and embed locally with BGE small English.
- Search with both the original question and the planner's rewrite. BM25 handles exact words and identifiers. Dense similarity handles paraphrases.
- Fuse rankings using reciprocal rank fusion. The researcher reranks six document candidates and up to three web results. Selected excerpts are sent to Groq. Tavily receives the generated search query when enabled.
- Each process keeps the most recent 256 query batches and embeddings in memory. A synthetic 5,000-passage test with repeated vectors measured a median of 12.4 ms cold and 4.3 ms warm across 12 runs each. This measures retrieval only, excluding provider calls and indexing.

With `REDIS_URL` configured, the [answer cache](app/core/cache.py) stores reviewed answers and sources for five minutes by default. Only standalone document questions qualify. The key hashes the request, corpus fingerprint and model endpoint. Change the cache version when updating prompts or policy. The stored values contain answer text and excerpts, so keep Redis private. Redis errors fall back to normal execution.

To demonstrate a cache hit, ask a document question, clear the conversation and repeat it with the same settings. The second run shows zero new tokens. A follow-up with conversation history runs the full workflow.

## Scale with Docker Compose

Set a Groq key and a random `API_TOKEN` of at least 32 characters in `.env`. The Compose deployment uses production mode, a shared Redis cache and two API replicas. It mounts the sample corpus unless you set `KNOWLEDGE_DIR` to your own folder. Enter the token in the UI sidebar.

```powershell
docker compose up --build -d
docker compose ps
docker compose up -d --scale api=3
```

Nginx resolves replica addresses through Docker DNS and sends each request to a replica with the fewest active connections. This suits long model calls. Nginx avoids replaying paid requests. Streamlit runs as one instance and holds session history. The API receives bounded history on each request, so any replica can serve the next turn.

Each replica loads its own index and enforces its own rate and concurrency limits. Defaults allow four concurrent runs and ten starts per minute per replica. Scaling raises aggregate limits and memory use. Size the replica count against provider quotas. This setup offers manual horizontal scaling. For public deployment, terminate TLS at an authenticated ingress and use a managed Redis service with access controls.

The standalone Docker image runs both services using the original launcher. It exposes port 8501 and keeps FastAPI on loopback. Production requires a Groq key and API token. The image runs as a non-root user and excludes local secrets and documents.

## Evaluation and operations

```powershell
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe evals.py --retrieval
.venv/Scripts/python.exe evals.py
```

The tests simulate providers and Redis. The retrieval evaluation uses the real local embedding model and reports top-1 accuracy on three sample questions. The final command requires a running API with the sample corpus and a working Groq key. It checks arithmetic, document answers, citations and injection blocking. These small checks are regression examples. Jenkins runs the offline suite and lint checks before building and deploying.

- `GET /healthz` checks process availability. `GET /readyz` checks startup and key presence.
- `GET /metrics` exposes Prometheus counters for outcomes, token usage, cache activity and retries, plus stage latency histograms. Scrape each replica directly for aggregate metrics.
- Set `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` to an OTLP HTTP traces endpoint to export spans. Logs include run IDs, timing and outcome. The application omits prompts and answers from its run logs.
- `POST /chat` accepts the original `messages`, `model_name`, `system_prompt` and `allow_search` fields, plus `use_knowledge` and optional `history`. Protected endpoints accept `Authorization: Bearer <API_TOKEN>`.

## Interview walkthrough

Start with the cost of four calls per question. Explain how structured handoffs let the reviewer reject a draft, and how caching an approved answer avoids paying for the same work twice. Demonstrate an exact product code and a paraphrased policy question. Then change a document, restart the API and show why the corpus fingerprint invalidates the old answer. Finally, explain why adding replicas increases concurrency while provider quotas still limit throughput.
