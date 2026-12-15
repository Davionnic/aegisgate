# AegisGate Architecture Guide

AegisGate is an OpenAI-compatible AI Gateway, two-tier semantic cache, bidirectional guardrail firewall, and multi-tenant FinOps control plane. This document details the internal request lifecycle, resilience mechanics, caching algorithms, streaming PII vault, and threat model.

---

## 1. System Design Principles

1. **Drop-in OpenAI Wire Compatibility**: Any client speaking `/v1/chat/completions` or `/v1/models` (OpenAI Python/Node SDKs, LangChain, LlamaIndex, curl) integrates with a two-line change (`base_url` + virtual `api_key`).
2. **Defense-in-Depth Before Egress**: Authentication, sliding-window rate limits, budget ceilings, prompt-injection detection, and PII redaction all execute *before* any token leaves the gateway to an upstream LLM provider.
3. **Zero-Key Deterministic Operability**: A built-in `mock` provider with configurable chaos fault injection (`chaos_error_rate`, `chaos_latency_ms`, `chaos_force_status`) allows full-stack testing, benchmarking, and failover validation without external API keys.
4. **Full Span-Level Observability**: Every request records microsecond-resolution spans (`SpanEvent`) capturing auth, guardrails, cache lookup, upstream attempts, failover retries, and rehydration.

---

## 2. Request Lifecycle Pipeline

Every `POST /v1/chat/completions` request traverses an ordered async pipeline. Short-circuits (rate limit `429`, budget exceeded `402`, guardrail block `400/403`, or L1/L2 cache hit `200`) avoid upstream latency and cost while still emitting complete telemetry traces.

```mermaid
sequenceDiagram
    autonumber
    participant Client as OpenAI SDK / Client
    participant API as FastAPI Proxy (/v1/chat/completions)
    participant Auth as Virtual Key & FinOps Guard
    participant FW as Bidirectional Guardrail & PII Vault
    participant Cache as Two-Tier L1/L2 Semantic Cache
    participant Router as Policy Router & Circuit Breakers
    participant Upstream as Upstream Provider (Groq/OpenAI/Anthropic/Gemini/Ollama/Mock)
    participant DB as Telemetry & Trace Store (SQLite/SQLAlchemy)

    Client->>API: POST /v1/chat/completions (Bearer ag_live_..., X-Aegis-Policy)
    API->>Auth: Validate key hash, scopes, RPM/TPM sliding window, USD budget
    alt Unauthorized / Rate Limited / Over Budget
        Auth-->>Client: 401 / 429 (Retry-After) / 402
    end

    API->>FW: Inspect prompt (Prompt Injection + PII Detectors)
    alt Injection score >= policy.injection_threshold
        FW->>DB: Persist blocked trace + emit guardrail.blocked webhook
        FW-->>Client: 400 Guardrail Blocked (X-Aegis-Guardrail-Action: blocked)
    end
    FW-->>API: Sanitized messages + ephemeral vault_map ({{PII_*}} -> raw)

    alt cache_enabled && !cache_bypass && !vault_map
        API->>Cache: Lookup L1 (SHA-256 exact) -> L2 (Cosine semantic >= threshold)
        alt L1_EXACT or L2_SEMANTIC Hit
            Cache->>DB: Record cache hit + saved_cost_usd + spans
            Cache-->>Client: 200 Completion / SSE replay (X-Aegis-Cache-Tier: l1_exact|l2_semantic)
        end
    end

    API->>Router: Resolve ordered provider chain (strategy + circuit health)
    loop Failover Chain until success or exhaustion
        Router->>Upstream: Dispatch sanitized prompt (non-stream or SSE stream)
        alt Transient Error (429 / 5xx / timeout / chaos fault)
            Upstream-->>Router: ProviderTransientError
            Router->>Router: Record failure -> update circuit breaker & EWMA
        else Success
            Upstream-->>Router: Completion / ProviderStreamDelta chunks
        end
    end

    Router->>FW: Rehydrate {{PII_*}} tokens (buffered for SSE chunk boundaries)
    FW-->>Client: Final JSON or SSE stream + X-Aegis-* telemetry headers
    API->>Cache: Populate L1/L2 cache (only when response is non-PII & cacheable)
    API->>DB: Persist RequestTrace, spans_json, token/cost ledger updates
```

---

## 3. Circuit Breaker State Machine & Adaptive Routing

Each upstream provider (`groq`, `openai`, `anthropic`, `gemini`, `ollama`, `mock`) maintains an in-memory circuit breaker paired with an Exponentially Weighted Moving Average (EWMA) latency tracker.

```mermaid
stateDiagram-v2
    [*] --> CLOSED

    CLOSED --> OPEN : consecutive_failures >= AEGISGATE_CIRCUIT_FAILURE_THRESHOLD (default 3)
    OPEN --> HALF_OPEN : elapsed >= AEGISGATE_CIRCUIT_RECOVERY_SECONDS (default 30s)
    HALF_OPEN --> CLOSED : probe request succeeds
    HALF_OPEN --> OPEN : probe request fails (resets recovery timer)

    note right of CLOSED
        All traffic eligible.
        Success resets consecutive_failures = 0
        and updates ewma_latency_ms.
    end note

    note right of OPEN
        Fail-fast skip during routing.
        Emits circuit.opened webhook.
        Traffic automatically cascades to fallback_chain.
    end note

    note right of HALF_OPEN
        Allows a single recovery probe
        to verify upstream health before
        restoring full traffic.
    end note
```

### Routing Strategies (`RoutingStrategy`)

Policies select how candidate providers from `primary_provider` + `fallback_chain` are ordered before failover execution:

| Strategy | Ordering Logic | Ideal Use Case |
| :--- | :--- | :--- |
| `priority` | Strict `primary_provider` followed by `fallback_chain` order, skipping `OPEN` circuits. | Deterministic primary/backup SLA tiers. |
| `lowest_latency` | Sorts healthy providers ascending by live `ewma_latency_ms`. | Interactive chat & voice assistants. |
| `lowest_cost` | Sorts healthy providers ascending by estimated blended USD per 1K tokens. | High-volume batch & background agents. |
| `weighted_canary` | Weighted probabilistic selection using `canary_weights`, falling back to remaining healthy providers on failure. | Gradual model/provider rollouts. |

Optional **Shadow Traffic** (`shadow_provider`) asynchronously mirrors eligible requests to a secondary provider without impacting client-perceived latency, enabling dark-launch quality and latency comparisons.

---

## 4. Two-Tier L1/L2 Semantic Cache Design

LLM calls are expensive and slow, yet production traffic frequently repeats exact or semantically equivalent queries (FAQ bots, RAG boilerplate, agent retries). AegisGate implements a two-tier in-memory cache with strict tenant and policy isolation:

### Tier 1 (`L1_EXACT`)
- **Key Construction**: `SHA-256(tenant_id || policy_slug || model || round(temperature, 2) || canonical_messages_json)`.
- **Lookup Complexity**: $O(1)$ dictionary lookup with TTL expiration (`AEGISGATE_DEFAULT_CACHE_TTL_SECONDS`, default `3600s`).
- **Behavior**: Instant sub-millisecond hit; zero upstream tokens consumed; records full estimated `saved_cost_usd`.

### Tier 2 (`L2_SEMANTIC`)
- **Vectorization**: Lightweight, zero-external-dependency normalized lexical + character n-gram TF vector (capturing both word overlap and morphological similarity) computed in microseconds on the normalized prompt text.
- **Similarity Metric**: Cosine similarity against TTL-valid entries within the **same `(tenant_id, policy_slug, model)` partition**.
- **Threshold**: Configurable per policy (`semantic_threshold`, default `0.88` via `AEGISGATE_DEFAULT_SEMANTIC_THRESHOLD`).
- **Safety Boundary**:
  - Requests with `aegis_cache_bypass: true` or `cache_enabled: false` bypass both tiers (`CacheHitTier.BYPASSED`).
  - Requests containing vaulted PII (`vault_map` non-empty) are **never** stored in shared cache entries, preventing cross-user PII leakage via semantic collision.

---

## 5. Reversible Streaming PII Token Vault

When a policy runs with `pii_mode: vault_rehydrate`, sensitive entities never reach third-party LLM providers, yet the end user receives a coherent, rehydrated response—even over Server-Sent Events (SSE).

### Outbound Vaulting
1. Outbound messages are scanned for structured PII patterns (emails, SSNs, credit cards with Luhn validation, phone numbers, API keys/secrets, IPv4 addresses).
2. Each unique match is replaced with a deterministic, model-friendly placeholder token such as `{{PII_EMAIL_1}}` or `{{PII_SSN_1}}`.
3. A request-scoped `vault_map: dict[str, str]` stores `{"{{PII_EMAIL_1}}": "ada.lovelace@example.com"}` strictly in RAM for the duration of the request; it is never persisted to disk or telemetry logs.

### Inbound SSE Chunk-Boundary Buffering
LLMs stream arbitrary subword tokens, meaning a placeholder like `{{PII_EMAIL_1}}` can be split across multiple SSE frames:

```text
Chunk 1: "Confirmation sent to {{"
Chunk 2: "PII_EMAIL"
Chunk 3: "_1}} for ticket #4821."
```

A naive per-chunk `str.replace()` would leak raw `{{PII_EMAIL_1}}` fragments. AegisGate solves this with a **streaming prefix-hold rehydrator**:

1. Incoming deltas append to a small lookahead buffer.
2. Any complete `{{PII_[A-Z0-9_]+}}` token in the buffer is immediately replaced via `vault_map`.
3. Before flushing text to the SSE stream, the rehydrator checks whether the buffer tail ends with a partial prefix of `{{PII_` (e.g., `{`, `{{`, `{{P`, `{{PII_EM`) or an unclosed `{{PII_...` sequence (bounded by a max token length cap).
4. All safe text preceding the potential token boundary is flushed immediately—preserving low TTFT—while only the trailing suspect prefix is held until the next chunk arrives (or flushed on stream termination).

---

## 6. Multi-Tenant FinOps & Sliding-Window Rate Limiting

AegisGate enforces hard governance boundaries per tenant and per virtual key:

- **Virtual API Keys**: Issued with `ag_live_...` prefixes; only the SHA-256 digest and display prefix are stored in SQLite (`virtual_keys`), never the raw secret. Keys carry explicit `KeyScope` permissions (`chat`, `telemetry:read`, `admin`).
- **Dual Sliding-Window Rate Limiter**: Evaluates both **RPM** (requests per minute) and **TPM** (estimated prompt + max_tokens per minute) over a 60-second sliding window per key. Exceeding either limit returns HTTP `429` with an accurate `Retry-After` header.
- **Hierarchical Budget Guardrails**: Each completion atomically increments `spent_usd` on both the `VirtualKey` and its parent `Tenant`. Requests whose key or tenant has reached `monthly_budget_usd` are rejected before upstream dispatch.
- **HMAC-Signed Alert Webhooks**: Asynchronous webhook dispatchers sign payloads (`budget.threshold`, `circuit.opened`, `guardrail.blocked`) with `HMAC-SHA256` using the tenant's registered webhook secret.

---

## 7. Threat Model

| Threat Category | Attack Vector | AegisGate Mitigation |
| :--- | :--- | :--- |
| **Prompt Injection & Jailbreaks** | Adversary embeds instruction overrides (`ignore previous instructions`, system prompt extraction, delimiter smuggling) in user/tool turns. | Multi-rule weighted injection scanner evaluates every inbound prompt against `policy.injection_threshold`; high-risk requests are blocked pre-egress (`GuardrailAction.BLOCKED`) and logged with findings. |
| **PII & Secret Exfiltration** | Sensitive customer PII or credentials in prompts sent to external LLM APIs or leaked into telemetry logs. | Bidirectional PII Vault (`vault_rehydrate` / `redact_only`) strips PII before upstream egress; telemetry previews store redacted text only; ephemeral `vault_map` is garbage-collected after response completion. |
| **Virtual Key Compromise** | Leaked client key used to access admin APIs or drain upstream provider credits. | Keys are hashed at rest (SHA-256), scoped (`chat` vs `admin`), bounded by per-key RPM/TPM sliding windows and hard `monthly_budget_usd` caps, and instantly revocable via `is_active = false`. |
| **Cross-Tenant Cache Poisoning** | Tenant A crafts a prompt to retrieve Tenant B's cached completion via semantic similarity. | L1 and L2 caches are strictly partitioned by `(tenant_id, policy_slug, model)`; any request touching PII bypasses cache insertion entirely. |
| **Upstream Outage / Latency Amplification** | Primary provider returns 429/5xx or stalls, exhausting worker threads and causing cascading client timeouts. | Async non-blocking `httpx` clients, per-provider circuit breakers (`CLOSED -> OPEN -> HALF_OPEN`), EWMA latency tracking, and automatic failover across `fallback_chain`. |
| **Webhook Spoofing** | Attacker posts forged `budget.threshold` or `circuit.opened` alerts to a tenant's webhook receiver. | Outbound webhooks include an `HMAC-SHA256` signature header derived from the tenant's per-webhook secret for constant-time verification. |
