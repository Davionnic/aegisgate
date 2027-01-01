import type {
  CacheStatsRead,
  ChaosConfigUpdate,
  ChatCompletionRequest,
  ChatCompletionResponse,
  ChatCompletionStreamChunk,
  DemoCredentialsRead,
  GuardrailInspectRequest,
  GuardrailInspectResponse,
  LiveTelemetryEvent,
  OverviewMetricsRead,
  ProviderHealthRead,
  RoutingPolicyCreate,
  RoutingPolicyRead,
  RoutingPolicyUpdate,
  StreamTelemetryHeaders,
  TenantCreate,
  TenantRead,
  TraceDetailRead,
  TraceSummaryRead,
  VirtualKeyCreate,
  VirtualKeyCreatedResponse,
  VirtualKeyRead,
} from "../types/gateway";

let adminToken = "";

export function setControlPlaneToken(token: string): void {
  adminToken = token.trim();
}

export function checkControlPlaneSession(): Promise<{ authenticated: boolean; auth_required: boolean }> {
  return apiRequest("/api/v1/control-plane/session");
}

async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(adminToken ? { Authorization: `Bearer ${adminToken}` } : {}),
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const errBody = (await response.json()) as {
        detail?: string | { message?: string };
        error?: { message?: string };
      };
      if (typeof errBody.detail === "string") {
        detail = errBody.detail;
      } else if (errBody.detail && typeof errBody.detail.message === "string") {
        detail = errBody.detail.message;
      } else if (errBody.error && typeof errBody.error.message === "string") {
        detail = errBody.error.message;
      }
    } catch {
      // Ignore non-JSON error bodies
    }
    throw new Error(detail);
  }

  return (await response.json()) as T;
}

export function fetchDemoCredentials(): Promise<DemoCredentialsRead> {
  return apiRequest<DemoCredentialsRead>("/api/v1/demo-credentials");
}

export function fetchOverviewMetrics(): Promise<OverviewMetricsRead> {
  return apiRequest<OverviewMetricsRead>("/api/v1/analytics/overview");
}

export interface TraceQueryParams {
  limit?: number;
  provider?: string;
  cache_tier?: string;
  guardrail_action?: string;
}

export function fetchTraces(params: TraceQueryParams = {}): Promise<TraceSummaryRead[]> {
  const qs = new URLSearchParams();
  qs.set("limit", String(params.limit ?? 50));
  if (params.provider) qs.set("provider", params.provider);
  if (params.cache_tier) qs.set("cache_tier", params.cache_tier);
  if (params.guardrail_action) qs.set("guardrail_action", params.guardrail_action);
  return apiRequest<TraceSummaryRead[]>(`/api/v1/traces?${qs.toString()}`);
}

export function fetchTraceDetail(traceId: string): Promise<TraceDetailRead> {
  return apiRequest<TraceDetailRead>(`/api/v1/traces/${encodeURIComponent(traceId)}`);
}

export function fetchCacheStats(): Promise<CacheStatsRead> {
  return apiRequest<CacheStatsRead>("/api/v1/cache/stats");
}

export function flushCache(): Promise<{ flushed: boolean }> {
  return apiRequest<{ flushed: boolean }>("/api/v1/cache/flush", { method: "POST" });
}

export function fetchPolicies(): Promise<RoutingPolicyRead[]> {
  return apiRequest<RoutingPolicyRead[]>("/api/v1/policies");
}

export function createPolicy(payload: RoutingPolicyCreate): Promise<RoutingPolicyRead> {
  return apiRequest<RoutingPolicyRead>("/api/v1/policies", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updatePolicy(
  slug: string,
  payload: RoutingPolicyUpdate,
): Promise<RoutingPolicyRead> {
  return apiRequest<RoutingPolicyRead>(`/api/v1/policies/${encodeURIComponent(slug)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function fetchProviders(): Promise<ProviderHealthRead[]> {
  return apiRequest<ProviderHealthRead[]>("/api/v1/providers");
}

export function updateProviderChaos(
  provider: string,
  payload: ChaosConfigUpdate,
): Promise<ProviderHealthRead> {
  return apiRequest<ProviderHealthRead>(
    `/api/v1/providers/${encodeURIComponent(provider)}/chaos`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}

export function tripProviderCircuit(provider: string): Promise<ProviderHealthRead> {
  return apiRequest<ProviderHealthRead>(
    `/api/v1/providers/${encodeURIComponent(provider)}/circuit/trip`,
    { method: "POST" },
  );
}

export function resetProviderCircuit(provider: string): Promise<ProviderHealthRead> {
  return apiRequest<ProviderHealthRead>(
    `/api/v1/providers/${encodeURIComponent(provider)}/circuit/reset`,
    { method: "POST" },
  );
}

export function inspectGuardrails(
  payload: GuardrailInspectRequest,
): Promise<GuardrailInspectResponse> {
  return apiRequest<GuardrailInspectResponse>("/api/v1/guardrails/inspect", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function fetchTenants(): Promise<TenantRead[]> {
  return apiRequest<TenantRead[]>("/api/v1/tenants");
}

export function createTenant(payload: TenantCreate): Promise<TenantRead> {
  return apiRequest<TenantRead>("/api/v1/tenants", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function fetchVirtualKeys(): Promise<VirtualKeyRead[]> {
  return apiRequest<VirtualKeyRead[]>("/api/v1/keys");
}

export function createVirtualKey(
  payload: VirtualKeyCreate,
): Promise<VirtualKeyCreatedResponse> {
  return apiRequest<VirtualKeyCreatedResponse>("/api/v1/keys", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function rotateVirtualKey(keyId: string): Promise<VirtualKeyCreatedResponse> {
  return apiRequest<VirtualKeyCreatedResponse>("/api/v1/keys/" + encodeURIComponent(keyId) + "/rotate", {
    method: "POST",
  });
}

export function toggleVirtualKey(keyId: string): Promise<VirtualKeyRead> {
  return apiRequest<VirtualKeyRead>(`/api/v1/keys/${encodeURIComponent(keyId)}/toggle`, {
    method: "POST",
  });
}

export type StreamConnectionState = "connecting" | "live" | "offline";

export function subscribeLiveEvents(
  onEvent: (event: LiveTelemetryEvent) => void,
  onStateChange: (state: StreamConnectionState) => void,
): () => void {
  onStateChange("connecting");
  // Native EventSource cannot send an Authorization header. Keep its automatic
  // reconnect in open demo mode; use authenticated fetch for protected mode.
  if (adminToken) {
    const token = adminToken;
    const controller = new AbortController();
    let retry: ReturnType<typeof setTimeout> | undefined;
    const connect = async () => {
      try {
        onStateChange("connecting");
        const response = await fetch("/api/v1/events/stream", {
          headers: { Authorization: `Bearer ${token}`, Accept: "text/event-stream" },
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (response.status === 401 || response.status === 403) {
          onStateChange("offline");
          return;
        }
        if (!response.ok || !response.body) throw new Error("Telemetry stream unavailable");
        onStateChange("live");
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        try {
          while (!controller.signal.aborted) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split("\n");
            buffer = lines.pop() ?? "";
            for (const line of lines) {
              if (!line.startsWith("data:")) continue;
              try {
                const event = JSON.parse(line.slice(5)) as LiveTelemetryEvent;
                if (event?.trace_id && !controller.signal.aborted) onEvent(event);
              } catch { /* Ignore malformed frames. */ }
            }
          }
        } finally {
          reader.releaseLock();
        }
      } catch { /* Reconnect interrupted network streams. */ }
      if (!controller.signal.aborted) {
        onStateChange("offline");
        retry = setTimeout(() => void connect(), 3000);
      }
    };
    void connect();
    return () => {
      controller.abort();
      clearTimeout(retry);
    };
  }
  const source = new EventSource("/api/v1/events/stream");

  source.onopen = () => {
    onStateChange("live");
  };

  source.onmessage = (evt: MessageEvent<string>) => {
    try {
      const parsed = JSON.parse(evt.data) as LiveTelemetryEvent;
      if (parsed && parsed.trace_id) {
        onEvent(parsed);
      }
    } catch {
      // Ignore keepalive / malformed frames
    }
  };

  source.onerror = () => {
    onStateChange("offline");
  };

  return () => {
    source.close();
  };
}

export interface StreamCompletionOptions {
  apiKey: string;
  request: ChatCompletionRequest;
  policySlug?: string;
  cacheBypass?: boolean;
  signal?: AbortSignal;
  onHeaders?: (headers: StreamTelemetryHeaders) => void;
  onToken?: (delta: string) => void;
}

export interface StreamCompletionResult {
  content: string;
  headers: StreamTelemetryHeaders;
  elapsedMs: number;
}

function extractAegisHeaders(response: Response): StreamTelemetryHeaders {
  return {
    traceId: response.headers.get("X-Aegis-Trace-Id"),
    provider: response.headers.get("X-Aegis-Provider"),
    cacheTier: response.headers.get("X-Aegis-Cache"),
    ttftMs: response.headers.get("X-Aegis-TTFT-Ms"),
    failovers: response.headers.get("X-Aegis-Failovers"),
    piiRedacted: response.headers.get("X-Aegis-PII-Redacted"),
    costUsd: response.headers.get("X-Aegis-Cost-USD"),
    statusCode: response.status,
  };
}

export async function runChatCompletion(
  options: StreamCompletionOptions,
): Promise<StreamCompletionResult> {
  const started = performance.now();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Authorization: `Bearer ${options.apiKey.trim()}`,
  };
  if (options.policySlug) {
    headers["X-Aegis-Policy"] = options.policySlug;
  }
  if (options.cacheBypass) {
    headers["X-Aegis-Cache-Bypass"] = "true";
  }

  const response = await fetch("/v1/chat/completions", {
    method: "POST",
    headers,
    body: JSON.stringify(options.request),
    signal: options.signal,
  });

  const telemetry = extractAegisHeaders(response);
  options.onHeaders?.(telemetry);

  if (!response.ok) {
    let message = `Gateway returned HTTP ${response.status}`;
    try {
      const payload = (await response.json()) as {
        detail?: string | { message?: string; reason?: string };
        error?: { message?: string };
      };
      if (typeof payload.detail === "string") {
        message = payload.detail;
      } else if (payload.detail && typeof payload.detail.message === "string") {
        message = payload.detail.message;
      } else if (payload.error && typeof payload.error.message === "string") {
        message = payload.error.message;
      }
    } catch {
      // Use fallback message
    }
    throw new Error(message);
  }

  const contentType = response.headers.get("content-type") ?? "";
  if (!options.request.stream || !contentType.includes("text/event-stream")) {
    const json = (await response.json()) as ChatCompletionResponse;
    const text = json.choices?.[0]?.message?.content ?? "";
    if (text) {
      options.onToken?.(text);
    }
    return {
      content: text,
      headers: telemetry,
      elapsedMs: performance.now() - started,
    };
  }

  if (!response.body) {
    return {
      content: "",
      headers: telemetry,
      elapsedMs: performance.now() - started,
    };
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let fullContent = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line.startsWith("data:")) continue;
      const dataStr = line.slice(5).trim();
      if (!dataStr || dataStr === "[DONE]") continue;
      try {
        const chunk = JSON.parse(dataStr) as ChatCompletionStreamChunk;
        const delta = chunk.choices?.[0]?.delta?.content ?? "";
        if (delta) {
          fullContent += delta;
          options.onToken?.(delta);
        }
      } catch {
        // Ignore partial or non-JSON SSE frames
      }
    }
  }

  return {
    content: fullContent,
    headers: telemetry,
    elapsedMs: performance.now() - started,
  };
}
