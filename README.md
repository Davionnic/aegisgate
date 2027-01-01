# AegisGate

> **Production OpenAI-Compatible AI Gateway, Two-Tier Semantic Cache, Bidirectional Guardrail Firewall & Multi-Tenant FinOps Control Plane.**

[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.x-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e.svg)](LICENSE)

AegisGate sits between your applications and upstream LLM providers (OpenAI, Groq, Anthropic, Gemini, Ollama, or the built-in zero-key Chaos/Mock provider). Swap `base_url` and `api_key` in any OpenAI SDK client to unlock semantic caching, reversible streaming PII protection, prompt-injection blocking, circuit-breaker failover, and real-time FinOps telemetry.

---

## System Architecture

```mermaid
flowchart LR
    Client["OpenAI SDK / App<br/>(Python, TS, curl)"]
    UI["Control Plane UI<br/>(React + Vite + Nginx)"]

    subgraph Gateway["AegisGate Control & Data Plane (FastAPI :8000)"]
        Auth["Virtual Keys &<br/>RPM/TPM + Budget Guard"]
        FW["Guardrail Firewall<br/>(Injection + PII Vault)"]
        Cache["Two-Tier Cache<br/>(L1 Exact + L2 Semantic)"]
        Router["Policy Router &<br/>Circuit Breakers"]
        Rehydrate["SSE Streaming<br/>PII Rehydrator"]
        DB[("SQLite / SQLAlchemy<br/>Traces, Spans & FinOps")]
    end

    subgraph Providers["Upstream LLM Providers"]
        Groq["Groq"]
        OpenAI["OpenAI"]
        Anthropic["Anthropic"]
        Gemini["Gemini"]
        Ollama["Ollama"]
        Mock["Zero-Key Mock /<br/>Chaos Provider"]
    end

    Client -->|"/v1/chat/completions"| Auth
    UI -->|"/api/* & /v1/*"| Auth
    Auth --> FW
    FW --> Cache
    Cache -->|"Cache Hit (L1/L2)"| Client
    Cache -->|"Cache Miss"| Router
    Router --> Groq & OpenAI & Anthropic & Gemini & Ollama & Mock
    Groq & OpenAI & Anthropic & Gemini & Ollama & Mock --> Rehydrate
    Rehydrate -->|"JSON / SSE + X-Aegis-* Headers"| Client
    Auth & FW & Cache & Router --> DB
```

For deep dives into the request pipeline, circuit breaker FSM, SSE chunk-boundary PII rehydration, and threat model, see [ARCHITECTURE.md](ARCHITECTURE.md).

---

## Key Capabilities

| Pillar | Capabilities |
| :--- | :--- |
| **OpenAI-Compatible Proxy** | Drop-in `/v1/chat/completions` (streaming SSE + non-streaming) and `/v1/models` with `X-Aegis-*` telemetry headers and `X-Aegis-Policy` routing overrides. |
| **Resilient Multi-Provider Routing** | `priority`, `lowest_latency` (EWMA), `lowest_cost`, and `weighted_canary` strategies, per-provider `CLOSED -> OPEN -> HALF_OPEN` circuit breakers, automatic failover, and shadow traffic. |
| **Two-Tier Semantic Cache** | Sub-millisecond L1 SHA-256 exact match + L2 cosine-similarity semantic cache partitioned by tenant/policy/model, with automatic PII bypass and `saved_cost_usd` accounting. |
| **Bidirectional Guardrail Firewall** | Multi-rule prompt-injection scanner + reversible PII Token Vault (`vault_rehydrate` / `redact_only`) with chunk-boundary buffering for SSE streams. |
| **Multi-Tenant FinOps & Governance** | SHA-256 hashed virtual API keys (`ag_live_...`), RBAC scopes (`chat`, `telemetry:read`, `admin`), sliding-window RPM/TPM rate limiting, monthly USD budgets, and HMAC-signed webhooks. |
| **Observability & Chaos Engineering** | OpenTelemetry-style microsecond span waterfalls (`spans_json`), live Command Center dashboard, interactive Firewall Sandbox, and runtime chaos fault injection (`chaos_error_rate`, `chaos_latency_ms`, `chaos_force_status`). |

---

## OpenAI SDK Drop-In Quickstart

Point any standard OpenAI client at AegisGate—no proprietary SDK required:

```python
import asyncio
from openai import AsyncOpenAI

async def main() -> None:
    async with AsyncOpenAI(
        base_url="http://localhost:8000/v1",
        api_key="ag_live_demo_aegisgate_showcase_key_2026",
    ) as client:
        response = await client.chat.completions.create(
            model="aegis-balanced",
            messages=[{"role": "user", "content": "Explain circuit breakers in one sentence."}],
            extra_headers={"X-Aegis-Policy": "balanced-prod"},
        )
        print(response.choices[0].message.content)

asyncio.run(main())
```

Run the complete streaming + semantic-cache + PII-vault walkthrough:

```bash
pip install openai
python examples/openai_sdk_demo.py
```

---

## Quickstart

### Option 1: Docker Compose (Recommended)

Starts the FastAPI gateway (`:8000`) and the React/Nginx Command Center (`:3000`) with zero external API keys required (auto-seeded demo tenant, policies, and built-in Mock/Chaos provider):

```bash
cp .env.example .env
docker compose up --build
```

- **Command Center UI**: `http://localhost:3000`
- **Gateway API & OpenAPI Docs**: `http://localhost:8000/docs`
- **Health Check**: `http://localhost:8000/health`

### Option 2: Local Development

```bash
# 1. Install backend (Python 3.12+) and frontend (Node 22+) dependencies
make install

# 2. Start the FastAPI gateway on http://localhost:8000
make dev-backend

# 3. In a second terminal, start the Vite frontend on http://localhost:5173
make dev-frontend
```

Optional: populate `OPENAI_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, or `OLLAMA_BASE_URL` in `.env` to route live traffic to real upstream providers.

---

## Virtual key rotation

On the FinOps & Keys page, choose **Rotate** for a virtual key and confirm.
Alternatively, call `POST /api/v1/keys/{key_id}/rotate` from the trusted
control plane. The response includes a one-time `raw_key`; copy it to the
client's secret store, then switch the client to the new key. The old secret
immediately stops authenticating new requests. Already authenticated requests
may finish.

Rotation keeps the same key ID, tenant, scopes, policy, budget, accumulated
spend, rate limit and active/revoked status. It does not reset accounting.
A revoked key remains revoked after rotation. The fixed showcase playground
key is excluded to keep the local demo functional; mint a separate key instead.

## Protect the control plane

The default local demo needs no administrator token. Before exposing a real
deployment, enable the optional separate administrator bearer authentication:

```bash
# Generate a fresh token using a trusted terminal; store it securely.
python -c "import secrets; print(secrets.token_urlsafe(32))"
# Set these in .env or a deployment secret manager (do not commit secrets):
# AEGISGATE_REQUIRE_ADMIN_AUTH=true
# AEGISGATE_ADMIN_API_KEY=<generated token>
```

Restart the backend after changing settings. All `/api/v1/` management APIs,
including logs, live SSE telemetry, key minting/rotation, and policy mutations,
then require `Authorization: Bearer <admin token>`. The dashboard prompts for
the token at runtime and keeps it only in memory until sign-out or reload.
Admin credentials do not replace virtual keys on `/v1/chat/completions`.
Health and the public model catalogue remain accessible.

Use HTTPS and restrict backend/dashboard network access; a single admin token
is not per-user RBAC. The optional demo seed uses a publicly documented virtual
key: for a real deployment set `AEGISGATE_AUTO_SEED=false`, provision policies
and keys via protected management endpoints, and use a fresh database or revoke
existing demo keys. Do not expose the default demo to untrusted clients.

---

## CLI Benchmark Showcase (`aegisgate`)

AegisGate ships with a Rich-powered Typer CLI for seeding, in-process or live load benchmarking, and declarative YAML scenario execution:

```bash
# Run an in-process mixed workload (semantic repeats, PII vaulting, injection probes)
aegisgate bench --requests 16 --concurrency 4 --in-process

# Run a declarative benchmark scenario with automated success-rate quality gate
aegisgate run-config examples/gateway_bench.yaml
```

```text
╭──────────────────── AegisGate Benchmark Summary ────────────────────╮
│ Policy           balanced-prod                                      │
│ Requests         32 (concurrency: 6, mode: in-process)              │
│ Success Rate     100.0% (non-blocked) | Guardrail Blocks: 4         │
│ Cache Hit Rate   37.5% (L1 Exact: 5 | L2 Semantic: 7)               │
│ Latency          Avg: 18.4 ms | P95: 42.1 ms | Avg TTFT: 6.2 ms     │
│ FinOps           Spend: $0.0042 | Cache Savings: $0.0029            │
╰─────────────────────────────────────────────────────────────────────╯
```

---

## Built-In Guardrails & Routing Reference

### Guardrail Modes & Actions

| Setting / Value | Behavior |
| :--- | :--- |
| `pii_mode: vault_rehydrate` | Replaces outbound PII (email, SSN, credit card, phone, secrets) with `[PII_*]` placeholders and transparently rehydrates inbound JSON and SSE streams. |
| `pii_mode: redact_only` | Permanently masks outbound PII without rehydrating responses. |
| `pii_mode: off` | Disables PII scanning for trusted internal workloads. |
| `block_injections: true` | Scores prompts against injection/jailbreak heuristics and blocks requests scoring $\ge$ `injection_threshold` (default `0.65`) with `GuardrailAction.BLOCKED`. |

### Routing Strategies

| Strategy | Description |
| :--- | :--- |
| `priority` | Routes to `primary_provider`, cascading through `fallback_chain` on transient errors (`429`/`5xx`/timeout) or `OPEN` circuits. |
| `lowest_latency` | Dynamically selects the healthy provider with the lowest live EWMA latency. |
| `lowest_cost` | Routes to the lowest estimated cost-per-token healthy provider. |
| `weighted_canary` | Splits traffic across providers using `canary_weights` for safe progressive rollouts. |

---

## Testing, Linting & CI

Every pull request runs parallel backend and frontend pipelines via `.github/workflows/ci.yml`:

```bash
make lint        # ruff check backend
make typecheck   # mypy backend/aegisgate
make test        # pytest backend/tests -v
make bench       # aegisgate bench --requests 16 --concurrency 4 --in-process
```

Frontend production verification:

```bash
cd frontend && npm ci && npm run build
```
