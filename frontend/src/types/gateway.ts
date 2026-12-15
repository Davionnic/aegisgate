export type NavTabId =
  | "command"
  | "traces"
  | "playground"
  | "chaos"
  | "firewall"
  | "finops";

export interface ChatMessageSchema {
  role: "system" | "user" | "assistant" | "tool";
  content: string;
}

export interface ChatCompletionRequest {
  model: string;
  messages: ChatMessageSchema[];
  temperature?: number;
  max_tokens?: number;
  stream?: boolean;
  user?: string | null;
  response_format?: Record<string, unknown> | null;
  aegis_policy?: string | null;
  aegis_cache_bypass?: boolean;
}

export interface UsageStats {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

export interface ChatCompletionChoice {
  index: number;
  message: ChatMessageSchema;
  finish_reason: string;
}

export interface ChatCompletionResponse {
  id: string;
  object: "chat.completion";
  created: number;
  model: string;
  choices: ChatCompletionChoice[];
  usage: UsageStats;
  aegis_meta: Record<string, unknown>;
}

export interface ChatDeltaMessage {
  role?: string | null;
  content?: string | null;
}

export interface ChatCompletionStreamChoice {
  index: number;
  delta: ChatDeltaMessage;
  finish_reason: string | null;
}

export interface ChatCompletionStreamChunk {
  id: string;
  object: "chat.completion.chunk";
  created: number;
  model: string;
  choices: ChatCompletionStreamChoice[];
}

export interface SpanRead {
  name: string;
  start_offset_ms: number;
  duration_ms: number;
  status: string;
  attributes?: Record<string, unknown>;
}

export interface TraceSummaryRead {
  trace_id: string;
  tenant_id: string;
  policy_slug: string;
  model_requested: string;
  provider_used: string;
  model_used: string;
  status_code: number;
  stream: boolean;
  cache_tier: string;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  saved_cost_usd: number;
  ttft_ms: number;
  total_latency_ms: number;
  failover_count: number;
  pii_redactions: number;
  guardrail_action: string;
  guardrail_reason: string | null;
  prompt_preview: string;
  created_at: string;
}

export interface TraceDetailRead extends TraceSummaryRead {
  response_preview: string;
  spans_json: SpanRead[];
}

export interface ProviderMatrixRow {
  provider: string;
  requests: number;
  avg_latency_ms: number;
  avg_ttft_ms: number;
  error_rate: number;
  total_cost_usd: number;
  circuit_state: string;
}

export interface TimeSeriesBucket {
  label: string;
  requests: number;
  cache_hits: number;
  avg_latency_ms: number;
  blocked: number;
}

export interface OverviewMetricsRead {
  total_requests: number;
  cache_hit_rate: number;
  l1_hits: intLike;
  l2_semantic_hits: intLike;
  avg_latency_ms: number;
  p95_latency_ms: number;
  avg_ttft_ms: number;
  failover_recoveries: number;
  guardrail_blocks: number;
  pii_tokens_redacted: number;
  total_cost_usd: number;
  total_saved_usd: number;
  provider_matrix: ProviderMatrixRow[];
  series: TimeSeriesBucket[];
}

type intLike = number;

export interface CacheStatsRead {
  l1_entries: number;
  l1_hits: number;
  l1_misses: number;
  l2_entries: number;
  l2_hits: number;
  l2_misses: number;
  combined_hit_rate: number;
}

export interface GuardrailInspectRequest {
  text: string;
  pii_mode: string;
  block_injections: boolean;
  injection_threshold: number;
}

export interface GuardrailFindingRead {
  category: string;
  rule: string;
  severity: number;
  snippet: string;
}

export interface GuardrailInspectResponse {
  action: string;
  risk_score: number;
  reason: string | null;
  vaulted_text: string;
  rehydrated_preview: string;
  pii_map: Record<string, string>;
  findings: GuardrailFindingRead[];
}

export interface DemoCredentialsRead {
  demo_api_key: string;
  demo_tenant_slug: string;
  default_policy_slug: string;
  policies: string[];
}

export interface TenantCreate {
  name: string;
  slug: string;
  monthly_budget_usd: number;
}

export interface TenantRead {
  id: string;
  name: string;
  slug: string;
  monthly_budget_usd: number;
  spent_usd: number;
  is_active: boolean;
  created_at: string;
}

export interface VirtualKeyCreate {
  tenant_id: string;
  name: string;
  scopes: string[];
  rpm_limit: number;
  tpm_limit: number;
  monthly_budget_usd: number;
  default_policy_slug: string;
}

export interface VirtualKeyRead {
  id: string;
  tenant_id: string;
  name: string;
  key_prefix: string;
  scopes: string[];
  rpm_limit: number;
  tpm_limit: number;
  monthly_budget_usd: number;
  spent_usd: number;
  default_policy_slug: string;
  is_active: boolean;
  last_used_at: string | null;
  created_at: string;
}

export interface VirtualKeyCreatedResponse extends VirtualKeyRead {
  raw_key: string;
}

export interface RoutingPolicyCreate {
  slug: string;
  name: string;
  description?: string;
  strategy: string;
  primary_provider: string;
  fallback_chain: string[];
  canary_weights?: Record<string, number>;
  shadow_provider?: string | null;
  cache_enabled?: boolean;
  semantic_threshold?: number;
  pii_mode?: string;
  block_injections?: boolean;
  injection_threshold?: number;
}

export interface RoutingPolicyUpdate {
  name?: string | null;
  description?: string | null;
  strategy?: string | null;
  primary_provider?: string | null;
  fallback_chain?: string[] | null;
  canary_weights?: Record<string, number> | null;
  shadow_provider?: string | null;
  cache_enabled?: boolean | null;
  semantic_threshold?: number | null;
  pii_mode?: string | null;
  block_injections?: boolean | null;
  injection_threshold?: number | null;
}

export interface RoutingPolicyRead {
  id: string;
  slug: string;
  name: string;
  description: string;
  strategy: string;
  primary_provider: string;
  fallback_chain: string[];
  canary_weights: Record<string, number>;
  shadow_provider: string | null;
  cache_enabled: boolean;
  semantic_threshold: number;
  pii_mode: string;
  block_injections: boolean;
  injection_threshold: number;
  is_default: boolean;
  created_at: string;
}

export interface ChaosConfigUpdate {
  enabled?: boolean | null;
  weight?: number | null;
  chaos_error_rate?: number | null;
  chaos_latency_ms?: number | null;
  chaos_force_status?: number | null;
}

export interface ProviderHealthRead {
  provider: string;
  display_name: string;
  default_model: string;
  enabled: boolean;
  live_key_configured: boolean;
  weight: number;
  circuit_state: string;
  failure_count: number;
  success_count: number;
  ewma_latency_ms: number;
  chaos_error_rate: number;
  chaos_latency_ms: number;
  chaos_force_status: number | null;
}

export interface LiveTelemetryEvent {
  trace_id: string;
  provider_used: string;
  cache_tier: string;
  status_code: number;
  total_latency_ms: number;
  failover_count: number;
  guardrail_action: string;
  pii_redactions: number;
  cost_usd: number;
  prompt_preview: string;
}

export interface StreamTelemetryHeaders {
  traceId: string | null;
  provider: string | null;
  cacheTier: string | null;
  ttftMs: string | null;
  failovers: string | null;
  piiRedacted: string | null;
  costUsd: string | null;
  statusCode: number;
}
