import type { SpanRead } from "../types/gateway";

interface SpanWaterfallProps {
  spans: SpanRead[];
  totalDurationMs: number;
}

type SpanVisualCategory = "ok" | "error" | "cache" | "guardrail";

function classifySpan(span: SpanRead): SpanVisualCategory {
  const status = span.status.toLowerCase();
  const name = span.name.toLowerCase();

  if (
    status === "error" ||
    status === "failed" ||
    status === "blocked" ||
    status === "timeout"
  ) {
    return "error";
  }
  if (status === "cache" || status === "hit" || name.includes("cache")) {
    return "cache";
  }
  if (
    status === "guardrail" ||
    name.includes("guardrail") ||
    name.includes("firewall") ||
    name.includes("pii") ||
    name.includes("vault")
  ) {
    return "guardrail";
  }
  return "ok";
}

function formatAttributes(attributes?: Record<string, unknown>): string {
  if (!attributes) return "";
  const entries = Object.entries(attributes).filter(
    ([, val]) => val !== null && val !== undefined && val !== "",
  );
  if (entries.length === 0) return "";
  return entries
    .slice(0, 4)
    .map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
    .join(" · ");
}

export function SpanWaterfall({ spans, totalDurationMs }: SpanWaterfallProps) {
  if (!spans || spans.length === 0) {
    return <div className="ops-empty">No span waterfall recorded for this trace.</div>;
  }

  const maxSpanEnd = spans.reduce(
    (acc, span) => Math.max(acc, span.start_offset_ms + span.duration_ms),
    0,
  );
  const scaleMs = Math.max(totalDurationMs, maxSpanEnd, 1);

  return (
    <div className="wf-container">
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          fontSize: "11px",
          fontFamily: "var(--font-mono)",
          color: "var(--text-muted)",
          marginBottom: "4px",
        }}
      >
        <span>SPAN EXECUTION TIMELINE ({spans.length} spans)</span>
        <div style={{ display: "flex", gap: "12px", alignItems: "center" }}>
          <span className="text-cyan">● ok</span>
          <span className="text-emerald">● cache</span>
          <span className="text-amber">● guardrail</span>
          <span className="text-rose">● error</span>
          <span>total {scaleMs.toFixed(1)} ms</span>
        </div>
      </div>

      {spans.map((span, idx) => {
        const category = classifySpan(span);
        const leftPct = Math.min(100, Math.max(0, (span.start_offset_ms / scaleMs) * 100));
        const rawWidthPct = (span.duration_ms / scaleMs) * 100;
        const widthPct = Math.min(100 - leftPct, Math.max(1.5, rawWidthPct));
        const attrSummary = formatAttributes(span.attributes);

        return (
          <div key={`${span.name}-${idx}`} style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
            <div className="wf-row">
              <div className="wf-name" title={span.name}>
                {span.name}
              </div>
              <div
                className="wf-track"
                title={`${span.name} | start +${span.start_offset_ms.toFixed(1)}ms | dur ${span.duration_ms.toFixed(1)}ms | status ${span.status}`}
              >
                <div
                  className={`wf-bar ${category}`}
                  style={{
                    left: `${leftPct}%`,
                    width: `${widthPct}%`,
                  }}
                />
              </div>
              <div className="wf-duration">{span.duration_ms.toFixed(1)} ms</div>
            </div>
            {attrSummary && (
              <div
                className="mono text-muted"
                style={{ fontSize: "10.5px", paddingLeft: "190px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
                title={attrSummary}
              >
                +{span.start_offset_ms.toFixed(1)}ms · {span.status} · {attrSummary}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
