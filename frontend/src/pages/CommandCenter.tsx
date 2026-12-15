import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Cpu,
  Database,
  DollarSign,
  Flame,
  RefreshCw,
  ShieldAlert,
  Trash2,
  Zap,
} from "lucide-react";
import { fetchCacheStats, fetchOverviewMetrics, flushCache } from "../api/client";
import type {
  CacheStatsRead,
  LiveTelemetryEvent,
  OverviewMetricsRead,
  TimeSeriesBucket,
} from "../types/gateway";

interface CommandCenterProps {
  liveEvents: LiveTelemetryEvent[];
  onInspectTrace: (traceId: string) => void;
}

function TrafficSvgChart({ series }: { series: TimeSeriesBucket[] }) {
  if (series.length === 0) {
    return <div className="ops-empty">No traffic buckets recorded yet.</div>;
  }

  const width = 620;
  const height = 180;
  const padX = 28;
  const padY = 20;
  const maxReq = Math.max(...series.map((s) => s.requests), 1);
  const slotW = (width - padX * 2) / Math.max(series.length, 1);
  const barW = Math.max(8, Math.min(28, slotW * 0.56));

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      style={{ width: "100%", height: "185px", display: "block" }}
      role="img"
      aria-label="Request volume and cache hits chart"
    >
      {[0, 0.25, 0.5, 0.75, 1].map((step) => {
        const y = height - padY - step * (height - padY * 2);
        return (
          <line
            key={step}
            x1={padX}
            y1={y}
            x2={width - padX}
            y2={y}
            stroke="#1c2639"
            strokeDasharray="3 3"
          />
        );
      })}

      {series.map((bucket, idx) => {
        const xCenter = padX + idx * slotW + slotW / 2;
        const totalH = (bucket.requests / maxReq) * (height - padY * 2);
        const cacheH = (bucket.cache_hits / maxReq) * (height - padY * 2);
        const blockedH = (bucket.blocked / maxReq) * (height - padY * 2);
        const baseY = height - padY;

        return (
          <g key={`${bucket.label}-${idx}`}>
            <rect
              x={xCenter - barW / 2}
              y={baseY - totalH}
              width={barW}
              height={Math.max(2, totalH)}
              rx={3}
              fill="rgba(6, 182, 212, 0.35)"
              stroke="#06b6d4"
              strokeWidth={1}
            >
              <title>
                {`${bucket.label}: ${bucket.requests} reqs, ${bucket.cache_hits} cache hits, ${bucket.blocked} blocked`}
              </title>
            </rect>
            {cacheH > 0 && (
              <rect
                x={xCenter - barW / 2}
                y={baseY - cacheH}
                width={barW}
                height={Math.max(2, cacheH)}
                rx={3}
                fill="#10b981"
              />
            )}
            {blockedH > 0 && (
              <rect
                x={xCenter - barW / 2}
                y={baseY - totalH}
                width={barW}
                height={Math.max(2, Math.min(blockedH, totalH))}
                rx={2}
                fill="#f43f5e"
              />
            )}
            <text
              x={xCenter}
              y={height - 4}
              textAnchor="middle"
              fill="#64748b"
              fontSize="9.5"
              fontFamily="JetBrains Mono, monospace"
            >
              {bucket.label}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

function LatencySvgChart({ series }: { series: TimeSeriesBucket[] }) {
  if (series.length === 0) {
    return <div className="ops-empty">No latency samples recorded yet.</div>;
  }

  const width = 620;
  const height = 180;
  const padX = 32;
  const padY = 20;
  const maxLat = Math.max(...series.map((s) => s.avg_latency_ms), 10);
  const stepX =
    series.length > 1 ? (width - padX * 2) / (series.length - 1) : 0;

  const points = series.map((bucket, idx) => {
    const x =
      series.length > 1 ? padX + idx * stepX : width / 2;
    const y =
      height - padY - (bucket.avg_latency_ms / maxLat) * (height - padY * 2);
    return { x, y, bucket };
  });

  const polyline = points.map((p) => `${p.x},${p.y}`).join(" ");
  const area = `${padX},${height - padY} ${polyline} ${points[points.length - 1].x},${height - padY}`;

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      style={{ width: "100%", height: "185px", display: "block" }}
      role="img"
      aria-label="Average latency trend chart"
    >
      <defs>
        <linearGradient id="aegisLatGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#f59e0b" stopOpacity="0.35" />
          <stop offset="100%" stopColor="#f59e0b" stopOpacity="0.02" />
        </linearGradient>
      </defs>

      {[0, 0.5, 1].map((ratio) => {
        const y = height - padY - ratio * (height - padY * 2);
        return (
          <g key={ratio}>
            <line
              x1={padX}
              y1={y}
              x2={width - padX}
              y2={y}
              stroke="#1c2639"
              strokeDasharray="3 3"
            />
            <text
              x={4}
              y={y + 3}
              fill="#64748b"
              fontSize="9"
              fontFamily="JetBrains Mono, monospace"
            >
              {Math.round(maxLat * ratio)}ms
            </text>
          </g>
        );
      })}

      {points.length > 1 && <polygon points={area} fill="url(#aegisLatGrad)" />}
      {points.length > 1 && (
        <polyline
          points={polyline}
          fill="none"
          stroke="#f59e0b"
          strokeWidth={2.2}
          strokeLinejoin="round"
        />
      )}

      {points.map((p, idx) => (
        <g key={`${p.bucket.label}-${idx}`}>
          <circle cx={p.x} cy={p.y} r={3.5} fill="#07090e" stroke="#f59e0b" strokeWidth={2}>
            <title>{`${p.bucket.label}: ${p.bucket.avg_latency_ms.toFixed(1)} ms`}</title>
          </circle>
          <text
            x={p.x}
            y={height - 4}
            textAnchor="middle"
            fill="#64748b"
            fontSize="9.5"
            fontFamily="JetBrains Mono, monospace"
          >
            {p.bucket.label}
          </text>
        </g>
      ))}
    </svg>
  );
}

function circuitBadgeClass(state: string): string {
  const normalized = state.toLowerCase();
  if (normalized === "closed") return "emerald";
  if (normalized === "half_open" || normalized === "half-open") return "amber";
  return "rose";
}

export function CommandCenter({ liveEvents, onInspectTrace }: CommandCenterProps) {
  const [overview, setOverview] = useState<OverviewMetricsRead | null>(null);
  const [cacheStats, setCacheStats] = useState<CacheStatsRead | null>(null);
  const [loading, setLoading] = useState(true);
  const [flushing, setFlushing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    try {
      setError(null);
      const [ov, cs] = await Promise.all([
        fetchOverviewMetrics(),
        fetchCacheStats(),
      ]);
      setOverview(ov);
      setCacheStats(cs);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load metrics");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData, liveEvents.length]);

  const handleFlushCache = async () => {
    try {
      setFlushing(true);
      await flushCache();
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cache flush failed");
    } finally {
      setFlushing(false);
    }
  };

  return (
    <>
      {error && <div className="ops-alert error">{error}</div>}

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "12px", flexWrap: "wrap" }}>
        <div className="mono text-secondary" style={{ fontSize: "12px" }}>
          GATEWAY TELEMETRY SNAPSHOT // L1 EXACT + L2 SEMANTIC + CIRCUIT BREAKERS
        </div>
        <div style={{ display: "flex", gap: "8px" }}>
          <button
            type="button"
            className="ops-btn sm"
            onClick={() => void loadData()}
            disabled={loading}
          >
            <RefreshCw size={13} />
            Refresh
          </button>
          <button
            type="button"
            className="ops-btn sm danger"
            onClick={() => void handleFlushCache()}
            disabled={flushing}
          >
            <Trash2 size={13} />
            {flushing ? "Flushing..." : "Flush L1/L2 Cache"}
          </button>
        </div>
      </div>

      <div className="ops-kpi-grid">
        <div className="ops-kpi-card">
          <div className="ops-kpi-label">
            <span>Total Requests</span>
            <Activity size={14} className="text-cyan" />
          </div>
          <div className="ops-kpi-value">{overview ? overview.total_requests : "--"}</div>
          <div className="ops-kpi-sub">
            Failovers recovered: <span className="text-amber">{overview?.failover_recoveries ?? 0}</span>
          </div>
        </div>

        <div className="ops-kpi-card">
          <div className="ops-kpi-label">
            <span>Cache Hit Rate</span>
            <Database size={14} className="text-emerald" />
          </div>
          <div className="ops-kpi-value text-emerald">
            {overview ? `${(overview.cache_hit_rate * 100).toFixed(1)}%` : "--"}
          </div>
          <div className="ops-kpi-sub">
            L1: {overview?.l1_hits ?? 0} · L2 Semantic: {overview?.l2_semantic_hits ?? 0}
          </div>
        </div>

        <div className="ops-kpi-card">
          <div className="ops-kpi-label">
            <span>Latency (Avg / P95)</span>
            <Zap size={14} className="text-amber" />
          </div>
          <div className="ops-kpi-value">
            {overview ? `${overview.avg_latency_ms.toFixed(0)}ms` : "--"}
          </div>
          <div className="ops-kpi-sub">
            P95: {overview ? `${overview.p95_latency_ms.toFixed(0)}ms` : "--"} · TTFT:{" "}
            {overview ? `${overview.avg_ttft_ms.toFixed(0)}ms` : "--"}
          </div>
        </div>

        <div className="ops-kpi-card">
          <div className="ops-kpi-label">
            <span>Firewall & PII Vault</span>
            <ShieldAlert size={14} className="text-rose" />
          </div>
          <div className="ops-kpi-value text-rose">
            {overview ? overview.guardrail_blocks : "--"}
          </div>
          <div className="ops-kpi-sub">
            PII Tokens Vaulted: <span className="text-cyan">{overview?.pii_tokens_redacted ?? 0}</span>
          </div>
        </div>

        <div className="ops-kpi-card">
          <div className="ops-kpi-label">
            <span>FinOps Spend / Saved</span>
            <DollarSign size={14} className="text-emerald" />
          </div>
          <div className="ops-kpi-value">
            {overview ? `$${overview.total_cost_usd.toFixed(4)}` : "--"}
          </div>
          <div className="ops-kpi-sub text-emerald">
            Saved via cache: ${overview ? overview.total_saved_usd.toFixed(4) : "0.0000"}
          </div>
        </div>
      </div>

      <div className="ops-grid-2">
        <div className="ops-card">
          <div className="ops-card-header">
            <h2 className="ops-card-title">
              <Activity size={14} className="text-cyan" />
              Throughput & Cache Hits
            </h2>
            <div style={{ display: "flex", gap: "8px", fontSize: "11px" }} className="mono">
              <span className="text-cyan">■ Total</span>
              <span className="text-emerald">■ Cache</span>
              <span className="text-rose">■ Blocked</span>
            </div>
          </div>
          <TrafficSvgChart series={overview?.series ?? []} />
        </div>

        <div className="ops-card">
          <div className="ops-card-header">
            <h2 className="ops-card-title">
              <Flame size={14} className="text-amber" />
              Average Latency Trend (ms)
            </h2>
            {cacheStats && (
              <span className="ops-badge emerald">
                L1 {cacheStats.l1_entries} · L2 {cacheStats.l2_entries} entries
              </span>
            )}
          </div>
          <LatencySvgChart series={overview?.series ?? []} />
        </div>
      </div>

      <div className="ops-grid-asymmetric">
        <div className="ops-card">
          <div className="ops-card-header">
            <h2 className="ops-card-title">
              <Cpu size={14} className="text-cyan" />
              Provider Health & Cost Matrix
            </h2>
          </div>
          <div className="ops-table-wrap">
            <table className="ops-table">
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>Circuit</th>
                  <th>Reqs</th>
                  <th>Avg Lat</th>
                  <th>TTFT</th>
                  <th>Err Rate</th>
                  <th>Spend</th>
                </tr>
              </thead>
              <tbody>
                {overview && overview.provider_matrix.length > 0 ? (
                  overview.provider_matrix.map((row) => (
                    <tr key={row.provider}>
                      <td className="mono" style={{ fontWeight: 600 }}>
                        {row.provider}
                      </td>
                      <td>
                        <span className={`ops-badge ${circuitBadgeClass(row.circuit_state)}`}>
                          {row.circuit_state}
                        </span>
                      </td>
                      <td className="mono">{row.requests}</td>
                      <td className="mono">{row.avg_latency_ms.toFixed(1)}ms</td>
                      <td className="mono">{row.avg_ttft_ms.toFixed(1)}ms</td>
                      <td className="mono">
                        <span className={row.error_rate > 0.05 ? "text-rose" : "text-emerald"}>
                          {(row.error_rate * 100).toFixed(1)}%
                        </span>
                      </td>
                      <td className="mono">${row.total_cost_usd.toFixed(4)}</td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={7} className="ops-empty">
                      No provider telemetry recorded yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="ops-card">
          <div className="ops-card-header">
            <h2 className="ops-card-title">
              <Zap size={14} className="text-emerald" />
              Live SSE Event Stream
            </h2>
            <span className="ops-badge cyan">{liveEvents.length} buffered</span>
          </div>
          {liveEvents.length === 0 ? (
            <div className="ops-empty">
              Waiting for live traffic on <code>/api/v1/events/stream</code>...
            </div>
          ) : (
            <div className="ops-feed-list">
              {liveEvents.map((evt) => (
                <div
                  key={evt.trace_id}
                  className="ops-feed-item"
                  style={{ cursor: "pointer" }}
                  onClick={() => onInspectTrace(evt.trace_id)}
                >
                  <span
                    className={`ops-badge ${
                      evt.status_code >= 400
                        ? "rose"
                        : evt.cache_tier !== "miss"
                          ? "emerald"
                          : "cyan"
                    }`}
                  >
                    {evt.status_code}
                  </span>
                  <div style={{ minWidth: 0 }}>
                    <div
                      className="mono"
                      style={{
                        fontSize: "11.5px",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {evt.provider_used} · {evt.cache_tier} · {evt.prompt_preview}
                    </div>
                    <div className="mono text-muted" style={{ fontSize: "10.5px" }}>
                      {evt.trace_id.slice(0, 12)} · {evt.guardrail_action}
                      {evt.pii_redactions > 0 ? ` · ${evt.pii_redactions} PII` : ""}
                      {evt.failover_count > 0 ? ` · ${evt.failover_count} failover` : ""}
                    </div>
                  </div>
                  <div className="mono text-secondary" style={{ fontSize: "11px" }}>
                    {evt.total_latency_ms.toFixed(0)}ms
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </>
  );
}
