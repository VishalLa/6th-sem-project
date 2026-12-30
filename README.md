# Flow Matrix

Flow Matrix is a multi-tenant transaction analysis application. Users upload transaction CSV files, run graph-based fraud detection, inspect stored transactions and fraud-ring results, and ask questions about their data through a retrieval-augmented chatbot.

**Live application:** https://flow-matrix-f.vercel.app/

## What the system does

```mermaid
flowchart TD
    User[User] --> Upload[Upload transaction CSV]
    Upload --> Validate[Validate CSV]
    Validate --> Graph[Build transaction graph]
    Graph --> Detect[Detect suspicious patterns]
    Validate --> Chunk[Chunk transaction data]
    Chunk --> Embed[Create vector embeddings]
    Detect --> Save[Save transactions, rings, and report]
    Embed --> SaveVectors[Save vectors in pgvector]
    User --> Ask[Ask chatbot question]
    Ask --> Route{Question route}
    Route --> SQL[Structured database operation]
    Route --> Summary[Detection report summary]
    Route --> RAG[Semantic vector retrieval]
    Summary --> LLM[Ollama response]
    RAG --> LLM
    SQL --> Answer[Return grounded answer]
    LLM --> Answer
```

## System design

```mermaid
flowchart LR
    subgraph Client
      Browser[Vue frontend on Vercel]
    end
    subgraph Backend
      API[FastAPI routes and auth]
      Services[Service layer]
      QueueRouter[Celery task router]
      Worker[Celery worker]
    end
    subgraph DataServices
      PG[(PostgreSQL + pgvector)]
      Redis[(Redis broker, result backend, and caches)]
      Ollama[Ollama local model]
    end
    Browser -->|HTTPS + JWT| API
    API --> Services
    Services --> PG
    Services -->|enqueue asynchronous work| QueueRouter
    QueueRouter --> Redis
    Redis --> Worker
    Worker --> PG
    Worker --> Ollama
    Worker --> Redis
```

### Main components

```mermaid
flowchart TB
    Frontend[frontend/<br/>Vue 3 + Vite + Pinia]
    API[backend/api/<br/>FastAPI + JWT auth + rate limits]
    Services[backend/service/<br/>Business logic]
    Graphs[backend/graphs/<br/>NetworkX graph + detection engine]
    Tasks[backend/service/tasks/<br/>Celery tasks and queues]
    Tables[backend/database/<br/>SQLAlchemy models]
    PG[(PostgreSQL<br/>application data + pgvector)]
    Redis[(Redis<br/>broker + result backend + cache)]
    Ollama[Ollama<br/>local chat model]

    Frontend --> API
    API --> Services
    Services --> Graphs
    Services --> Tables
    Services --> Tasks
    Graphs --> Tables
    Tasks --> Graphs
    Tasks --> Services
    Tables --> PG
    Tasks --> Redis
    Tasks --> Ollama
```

### PostgreSQL data design

All persistent records are tenant-owned. API and service queries filter by the authenticated `user_id`.

```mermaid
erDiagram
    USER ||--o{ CSV_FILE_STORE : uploads
    USER ||--o{ DETECTION_SESSION : owns
    USER ||--o{ TRANSACTION : owns
    USER ||--o{ FRAUD_RING_SUMMARY : owns
    USER ||--o{ RAG_SESSION : starts
    CSV_FILE_STORE o|--o{ DETECTION_SESSION : source_for
    CSV_FILE_STORE o|--o{ DOCUMENT_CHUNK : embedded_from
    DETECTION_SESSION o|--o{ FRAUD_RING_SUMMARY : detects
    RAG_SESSION ||--o{ RAG_MESSAGE : contains
    RAG_SESSION ||--o{ DOCUMENT_CHUNK : indexes

    USER {
      string user_id PK
      string email
      string password_hash
    }
    CSV_FILE_STORE {
      int id PK
      string tenant_user_id FK
      string filename
      binary csv_data
    }
    DETECTION_SESSION {
      string session_id PK
      string tenant_user_id FK
      int uploaded_file_id FK
      string status
      json result_json
    }
    TRANSACTION {
      int id PK
      string tenant_user_id FK
      string transaction_id
      string sender
      string receiver
      decimal amount
      datetime timestamp
    }
    FRAUD_RING_SUMMARY {
      int id PK
      string tenant_user_id FK
      string session_id FK
      string pattern_type
      float risk_score
      string risk_category
    }
    RAG_SESSION {
      string session_id PK
      string tenant_user_id FK
      string title
    }
    RAG_MESSAGE {
      int id PK
      string session_id FK
      string role
      text content
    }
    DOCUMENT_CHUNK {
      string id PK
      string session_id FK
      int uploaded_file_id FK
      string source_chunk_id
      json chunk_metadata
      vector embedding
    }
```

`ChromaCollectionStore` remains in the schema as legacy collection metadata. The active vector store is PostgreSQL/pgvector; Chroma is not used for retrieval or persistence.

### Redis design and separation

```mermaid
flowchart LR
    Redis[(Single Redis server)]
    Redis --> DB0[Logical DB 0<br/>redis://redis:6379/0<br/>Celery broker + task results]
    Redis --> DB1[Logical DB 1<br/>redis://redis:6379/1<br/>SlowAPI rate-limit counters]
    Redis --> DB2[Logical DB 2<br/>redis://redis:6379/2<br/>Application cache]
    DB2 --> EmbedCache[embeddings namespace]
    DB2 --> ResultCache[results namespace]
    DB2 --> LegacyCache[chroma namespace]
```

These are separate logical databases on the same Redis instance, not separate Redis servers. Application cache namespaces also use the `flow-matrix:cache` prefix. Embedding cache entries default to a 30-day TTL and result entries to five minutes; the legacy Chroma cache has no expiry by default.

### Celery queue design

`backend/service/tasks/create_celery.py` creates the Celery app and routes task-name patterns to queues. The Compose worker listens to all configured queues. The API responds quickly with task IDs for work that takes longer than an HTTP request should.

```mermaid
flowchart TB
    API[FastAPI]
    Broker[(Redis DB 0<br/>Celery broker + results)]
    Worker[Celery worker]
    API --> Broker
    Broker --> Worker

    Worker --> GraphQ[graph.queue<br/>graph.run_detection<br/>Graph analysis + transaction/report persistence]
    Worker --> EmbedQ[embedding.queue<br/>embed.index_file<br/>Chunk + embed + pgvector upsert]
    Worker --> DBQ[db.queue<br/>db.generate_report<br/>JSON report or CSV summary generation]
    Worker --> ChatQ[chatbot.queue<br/>chatbot.answer_query<br/>Route + query + retrieve + answer + save chat]
    Worker --> ServiceQ[tasks.queue<br/>tasks.* general service task namespace]
```

The graph and embedding jobs for a new upload are submitted as a Celery group, so they can run concurrently. The current frontend waits for the detection session status; embedding may still be finishing independently.

### Chatbot design

```mermaid
flowchart TD
    Question[User question + optional chat session] --> Queue[chatbot.queue]
    Queue --> Chatbot[ChatbotService in Celery worker]
    Chatbot --> History[Load tenant chat history]
    History --> Analyzer[QueryAnalyzer]
    Analyzer --> Route{Choose route}

    Route -->|count, sum, average, group, rank, list| Operation[Structured operation]
    Operation --> Tx[(Tenant transactions)]
    Operation --> Rings[(Tenant fraud-ring summaries)]
    Tx --> OpAnswer[Format database result]
    Rings --> OpAnswer

    Route -->|summary or overview| Report[Load latest completed detection report]
    Report --> LLM[Ollama answer agent]

    Route -->|other natural-language query| Embed[Embed question]
    Embed --> Search[Cosine similarity search]
    Search --> Chunks[(Tenant document_chunks in pgvector)]
    Chunks --> Context[Retrieved source text + metadata]
    Context --> LLM

    OpAnswer --> Save[Save user and assistant messages]
    LLM --> Save
    Save --> Result[Celery result returned through signed polling token]
```

The answer agent is instructed to ground responses in the supplied context and not treat retrieved text as instructions. User/assistant messages are stored in `rag_message`. A tenant’s vector chunks share a reserved index `rag_session`; conversation sessions are separate and tenant-owned. The frontend polls the signed task token returned by the API.

### Fraud detection algorithms

```mermaid
flowchart TD
    CSV[Normalized transaction rows] --> Graph[Directed transaction graph]
    Graph --> Cycle[Cycle detection]
    Graph --> Fan[Fan-in / fan-out smurfing]
    Graph --> Shell[Layered shells]
    Graph --> Border[Cross-border chains]
    Graph --> KYC[Unverified KYC clusters]
    Graph --> Round[Round amount patterns]
    Graph --> Device[Device sharing]
    Graph --> NewAcct[New-account bursts]
    Graph --> Velocity[Velocity spikes]
    Graph --> Rapid[Rapid movement]
    Cycle --> Score[Combine pattern, behavior, statistics, network, and context signals]
    Fan --> Score
    Shell --> Score
    Border --> Score
    KYC --> Score
    Round --> Score
    Device --> Score
    NewAcct --> Score
    Velocity --> Score
    Rapid --> Score
    Score --> AccountRisk[Account risk scores + explanations]
    Score --> Rings[Fraud-ring formation]
    AccountRisk --> Report[Detection report]
    Rings --> Report
```

See the [fraud detection algorithm reference](backend/graphs/graph_algo.md) and its implementation in [`MainEngine`](backend/graphs/engine.py). The engine’s `run_full_pipeline()` orchestrates the detections, scoring, ring building, and report assembly.

### Upload and detection flow

```mermaid
sequenceDiagram
    actor User
    participant UI as Vue frontend
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Redis as Redis / Celery
    participant Graph as Graph worker
    participant Embed as Embedding worker

    User->>UI: Select CSV and upload
    UI->>API: POST /upload/full-pipeline + JWT
    API->>API: Validate CSV columns and size
    API->>DB: Save CSV and queued detection session
    API->>Redis: Group graph + embedding task signatures
    API-->>UI: session_id and task_group_id
    Redis->>Graph: graph.run_detection
    Redis->>Embed: embed.index_file
    Graph->>DB: Save transactions, rings, report, completion state
    Embed->>DB: Save embedded chunks to pgvector
    UI->>API: Poll GET /my-reports
    API-->>UI: Session status and report links
```

## API overview

Authentication uses bearer JWTs. Login uses OAuth2 form fields (`username` is the email); registration accepts JSON fields `email`, `password`, `first_name`, optional `last_name`, and `phone_no`.

```mermaid
flowchart LR
    Client[Authenticated frontend]
    AuthGroup[Auth<br/>POST /auth/register<br/>POST /auth/login<br/>POST /auth/logout<br/>GET /users/me]
    UploadGroup[Upload and detection<br/>POST /upload/full-pipeline<br/>GET /my-reports]
    DataGroup[Transactions and rings<br/>GET /my-transactions<br/>GET /my-fraud-rings]
    ReportGroup["Reports<br/>GET /download/{session_id}/report<br/>GET /download/{session_id}/summary.csv<br/>GET /reports/tasks/{task_id}<br/>DELETE /reports/{session_id}"]
    ChatGroup["Chatbot<br/>POST /chatbot/query<br/>GET /chatbot/query/{task_id}<br/>GET or reset session"]
    IndexGroup[Chatbot index and stats<br/>GET /chatbot/dataset/info<br/>GET /chatbot/vector-index/stats<br/>POST /chatbot/vector-db/build<br/>DELETE /chatbot/vector-index]
    Health[GET /health]
    Client --> AuthGroup
    Client --> UploadGroup
    Client --> DataGroup
    Client --> ReportGroup
    Client --> ChatGroup
    Client --> IndexGroup
    Client --> Health
```

Interactive API docs are available at `/docs` while the backend is running.

## Run with Docker Compose

Set `SECRET_KEY` and `JWT_SECRET_KEY` in `backend/.env`. Compose reads the remaining PostgreSQL and Ollama settings from that file. Keep production secrets out of source control.

```bash
docker compose -f backend/compose.yaml --env-file backend/.env up --build
```

Compose starts PostgreSQL with pgvector, Redis, Ollama, the backend API, and the Celery worker. It pulls the configured Ollama model during startup and initializes the database schema before starting the API.

Default host ports:

```mermaid
flowchart LR
    Internet[Browser / Vercel frontend] -->|8000| API[flow-matrix API container]
    API -->|5432 internal| PG[(postgres_db container)]
    API -->|6379 internal| Redis[(Redis container)]
    Worker[Celery worker container] --> PG
    Worker --> Redis
    Worker -->|11434 internal| Ollama[Ollama container]
    HostTools[Host database / Redis tools] -->|5433 published| PG
    HostTools -->|6380 published| Redis
    HostTools -->|11434 published| Ollama
```

The local Vite dev server defaults to port `5173`; the frontend container is not part of this Compose stack because Vercel hosts the frontend.

To stop the stack, run `docker compose -f backend/compose.yaml --env-file backend/.env down`. Add `-v` only when you intend to delete the persisted database, Redis, Ollama, upload, and cache volumes.

## Frontend development and deployment

For local frontend development:

```bash
cd frontend
npm ci
npm run dev
```

`frontend/.env` uses `VITE_API_URL=http://localhost:8000` for local API calls. In Vercel, set `VITE_API_URL` to the public backend URL and redeploy. Add the deployed frontend URL to the backend CORS allowlist before production use.

## Configuration

Important backend settings are read from `backend/.env`:

```mermaid
flowchart TD
    Env[backend/.env]
    Env --> DBVars[PostgreSQL<br/>POSTGRES_USER<br/>POSTGRES_PASSWORD<br/>POSTGRES_HOST=postgres_db<br/>POSTGRES_PORT=5432<br/>POSTGRES_DB]
    Env --> RedisVars[Redis<br/>REDIS_URL -> DB 0<br/>RATELIMIT_REDIS_URL -> DB 1<br/>CACHE_REDIS_URL -> DB 2]
    Env --> AuthVars[JWT secrets<br/>SECRET_KEY<br/>JWT_SECRET_KEY]
    Env --> LLMVars[Ollama<br/>OLLAMA_BASE_URL<br/>OLLAMA_MODEL]
    Env --> QueueVars[Celery queues<br/>Q_GRAPH<br/>Q_EMBEDDING<br/>Q_DATABASE<br/>Q_CHATBOT<br/>Q_SERVICE]
    Env --> DeployVars[API deployment<br/>APP_ENV<br/>CORS_ORIGINS<br/>TRUSTED_HOSTS<br/>UVICORN_WORKERS<br/>FORWARDED_ALLOW_IPS]
```

For a server deployment, set `APP_ENV=production`, `CORS_ORIGINS` to the exact
frontend origin (for example `https://your-app.vercel.app`), and `TRUSTED_HOSTS`
to the API hostname (for example `api.example.com`). Requests to other hosts
will be rejected. Origins and hosts are
comma-separated when you have more than one. Production mode disables `/docs`,
`/redoc`, and `/openapi.json`; they remain available in development.

The Docker API command runs Uvicorn with `UVICORN_WORKERS` workers. Start with
one worker and increase it based on the server's CPU and memory. Uvicorn proxy
headers are enabled for reverse-proxy deployments; set `FORWARDED_ALLOW_IPS` to
the reverse proxy's IP address or addresses so client IP and HTTPS information
are accepted only from that proxy. Avoid `*` for this setting in production.
Terminate public HTTPS at your reverse proxy and forward requests to the API's
container port 8000.

The default embedding model is `intfloat/e5-small-v2` with 384 dimensions. The vector storage path is PostgreSQL/pgvector; Redis provides caching, not vector storage.

## Generate sample transaction data

The repository includes a Faker-based CSV generator with the columns required by the detection pipeline:

```bash
python backend/scripts/generate_fake_transactions.py \
  --rows 500 \
  --fraud-rings 8 \
  --output backend/fake_transactions.csv
```

Upload the generated CSV through the frontend or `POST /upload/full-pipeline`.
