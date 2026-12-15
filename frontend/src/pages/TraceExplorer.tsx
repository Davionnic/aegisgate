import { useCallback, useEffect, useState } from "react";
import { Filter, ListTree, RefreshCw, X } from "lucide-react";
import { fetchTraceDetail, fetchTraces } from "../api/client";
import { SpanWaterfall } from "../components/SpanWaterfall";
import type { TraceDetailRead, TraceSummaryRead } from "../types/gateway";

interface TraceExplorerProps {
  initialTraceId?: string | null;
  onClearInitialTrace?: () => void;
}

function cacheBadge(tier: string): string {
  if (tier === "l1_exact") return "emerald";
  if (tier === "l2_semantic") return "cyan";
  return "slate";
}

function guardrailBadge(action: string): string {
  if (action === "block") return "rose";
  if (action === "redact") return "amber";
  return "emerald";
}

export function TraceExplorer({
  initialTraceId,
  onClearInitialTrace,
}: TraceExplorerProps) {
  const [traces, setTraces] = useState<TraceSummaryRead[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(initialTraceId ?? null);
  const [detail, setDetail] = useState<TraceDetailRead | null>(null);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [providerFilter, setProviderFilter] = useState("");
  const [cacheFilter, setCacheFilter] = useState("");
  const [guardrailFilter, setGuardrailFilter] = useState("");

  const loadTraces = useCallback(async () => {
    try {
      setLoadingList(true);
      setError(null);
      const rows = await fetchTraces({
        limit: 50,
        provider: providerFilter || undefined,
        cache_tier: cacheFilter || undefined,
        guardrail_action: guardrailFilter || undefined,
      });
      setTraces(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load traces");
    } finally {
      setLoadingList(false);
    }
  }, [providerFilter, cacheFilter, guardrailFilter]);

  useEffect(() => {
    void loadTraces();
  }, [loadTraces]);

  useEffect(() => {
    if (initialTraceId) {
      setSelectedId(initialTraceId);
    }
  }, [initialTraceId]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    const loadDetail = async () => {
      try {
        setLoadingDetail(true);
        const data = await fetchTraceDetail(selectedId);
        if (!cancelled) {
          setDetail(data);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load trace detail");
        }
      } finally {
        if (!cancelled) {
          setLoadingDetail(false);
        }
      }
    };
    void loadDetail();
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  return (
    <>
      {error && <div className="ops-alert error">{error}</div>}

      <div className="ops-card">
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
            gap: "12px",
            alignItems: "end",
          }}
        >
          <div className="ops-field">
            <label>Provider</label>
            <select
              className="ops-select"
              value={providerFilter}
              onChange={(e) => setProviderFilter(e.target.value)}
            >
              <option value="">All Providers</option>
              <option value="groq">groq</option>
              <option value="openai">openai</option>
              <option value="anthropic">anthropic</option>
              <option value="mock">mock</option>
              <option value="cache">cache</option>
              <option value="guardrail">guardrail</option>
            </select>
          </div>

          <div className="ops-field">
            <label>Cache Tier</label>
            <select
              className="ops-select"
              value={cacheFilter}
              onChange={(e) => setCacheFilter(e.target.value)}
            >
              <option value="">All Cache Tiers</option>
              <option value="l1_exact">l1_exact</option>
              <option value="l2_semantic">l2_semantic</option>
              <option value="miss">miss</option>
            </select>
          </div>

          <div className="ops-field">
            <label>Guardrail Action</label>
            <select
              className="ops-select"
              value={guardrailFilter}
              onChange={(e) => setGuardrailFilter(e.target.value)}
            >
              <option value="">All Actions</option>
              <option value="allow">allow</option>
              <option value="redact">redact</option>
              <option value="block">block</option>
            </select>
          </div>

          <div style={{ display: "flex", gap: "8px" }}>
            <button
              type="button"
              className="ops-btn primary"
              onClick={() => void loadTraces()}
              disabled={loadingList}
            >
              <RefreshCw size={13} />
              Refresh
            </button>
            {(providerFilter || cacheFilter || guardrailFilter) && (
              <button
                type="button"
                className="ops-btn"
                onClick={() => {
                  setProviderFilter("");
                  setCacheFilter("");
                  setGuardrailFilter("");
                }}
              >
                <Filter size={13} />
                Reset
              </button>
            )}
          </div>
        </div>
      </div>

      {selectedId && (
        <div className="ops-card" style={{ borderColor: "rgba(6, 182, 212, 0.45)" }}>
          <div className="ops-card-header">
            <h2 className="ops-card-title">
              <ListTree size={14} className="text-cyan" />
              Trace Inspector // <span className="mono text-cyan">{selectedId}</span>
            </h2>
            <button
              type="button"
              className="ops-btn sm"
              onClick={() => {
                setSelectedId(null);
                onClearInitialTrace?.();
              }}
            >
              <X size={13} />
              Close
            </button>
          </div>

          {loadingDetail || !detail ? (
            <div className="ops-empty">Loading trace waterfall...</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
              <div style={{ display: "flex", flexWrap: "wrap", gap: "8px" }}>
                <span className={`ops-badge ${detail.status_code >= 400 ? "rose" : "emerald"}`}>
                  HTTP {detail.status_code}
                </span>
                <span className="ops-badge cyan">provider: {detail.provider_used}</span>
                <span className="ops-badge slate">model: {detail.model_used}</span>
                <span className={`ops-badge ${cacheBadge(detail.cache_tier)}`}>
                  cache: {detail.cache_tier}
                </span>
                <span className={`ops-badge ${guardrailBadge(detail.guardrail_action)}`}>
                  firewall: {detail.guardrail_action}
                </span>
                <span className="ops-badge slate">
                  ttft: {detail.ttft_ms.toFixed(1)}ms / total: {detail.total_latency_ms.toFixed(1)}ms
                </span>
                <span className="ops-badge slate">
                  tokens: {detail.prompt_tokens} in / {detail.completion_tokens} out
                </span>
                <span className="ops-badge emerald">
                  cost: ${detail.cost_usd.toFixed(5)} (saved ${detail.saved_cost_usd.toFixed(5)})
                </span>
                {detail.failover_count > 0 && (
                  <span className="ops-badge amber">failovers: {detail.failover_count}</span>
                )}
                {detail.pii_redactions > 0 && (
                  <span className="ops-badge violet">pii vaulted: {detail.pii_redactions}</span>
                )}
              </div>

              {detail.guardrail_reason && (
                <div className="ops-alert error">
                  Guardrail Reason: {detail.guardrail_reason}
                </div>
              )}

              <SpanWaterfall
                spans={detail.spans_json}
                totalDurationMs={detail.total_latency_ms}
              />

              <div className="ops-grid-2">
                <div className="ops-field">
                  <label>Prompt Preview</label>
                  <div className="ops-code-block">{detail.prompt_preview || "(empty)"}</div>
                </div>
                <div className="ops-field">
                  <label>Response Preview</label>
                  <div className="ops-code-block">{detail.response_preview || "(empty)"}</div>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      <div className="ops-card">
        <div className="ops-card-header">
          <h2 className="ops-card-title">
            <ListTree size={14} className="text-cyan" />
            Recent Gateway Traces ({traces.length})
          </h2>
          <span className="mono text-muted" style={{ fontSize: "11px" }}>
            Click any row to inspect span waterfall
          </span>
        </div>

        <div className="ops-table-wrap">
          <table className="ops-table">
            <thead>
              <tr>
                <th>Trace ID</th>
                <th>Status</th>
                <th>Provider / Model</th>
                <th>Cache</th>
                <th>Guardrail</th>
                <th>Latency</th>
                <th>Failovers</th>
                <th>Cost</th>
                <th>Prompt Preview</th>
              </tr>
            </thead>
            <tbody>
              {traces.length === 0 ? (
                <tr>
                  <td colSpan={9} className="ops-empty">
                    {loadingList ? "Loading traces..." : "No traces match the active filters."}
                  </td>
                </tr>
              ) : (
                traces.map((trace) => (
                  <tr
                    key={trace.trace_id}
                    className={`clickable ${selectedId === trace.trace_id ? "selected" : ""}`}
                    onClick={() => setSelectedId(trace.trace_id)}
                  >
                    <td className="mono text-cyan">{trace.trace_id.slice(0, 12)}</td>
                    <td>
                      <span
                        className={`ops-badge ${trace.status_code >= 400 ? "rose" : "emerald"}`}
                      >
                        {trace.status_code}
                      </span>
                    </td>
                    <td>
                      <div className="mono" style={{ fontWeight: 600 }}>
                        {trace.provider_used}
                      </div>
                      <div className="mono text-muted" style={{ fontSize: "10.5px" }}>
                        {trace.model_used}
                      </div>
                    </td>
                    <td>
                      <span className={`ops-badge ${cacheBadge(trace.cache_tier)}`}>
                        {trace.cache_tier}
                      </span>
                    </td>
                    <td>
                      <span className={`ops-badge ${guardrailBadge(trace.guardrail_action)}`}>
                        {trace.guardrail_action}
                        {trace.pii_redactions > 0 ? ` (${trace.pii_redactions})` : ""}
                      </span>
                    </td>
                    <td className="mono">
                      {trace.total_latency_ms.toFixed(1)}ms
                      <div className="text-muted" style={{ fontSize: "10.5px" }}>
                        ttft {trace.ttft_ms.toFixed(0)}ms
                      </div>
                    </td>
                    <td className="mono">
                      {trace.failover_count > 0 ? (
                        <span className="ops-badge amber">{trace.failover_count}</span>
                      ) : (
                        <span className="text-muted">0</span>
                      )}
                    </td>
                    <td className="mono">${trace.cost_usd.toFixed(5)}</td>
                    <td
                      style={{
                        maxWidth: "240px",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                      title={trace.prompt_preview}
                    >
                      {trace.prompt_preview}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
