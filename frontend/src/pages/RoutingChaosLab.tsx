import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Flame,
  GitBranch,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  ZapOff,
} from "lucide-react";
import {
  createPolicy,
  fetchPolicies,
  fetchProviders,
  resetProviderCircuit,
  tripProviderCircuit,
  updatePolicy,
  updateProviderChaos,
} from "../api/client";
import type { ProviderHealthRead, RoutingPolicyRead } from "../types/gateway";

interface ChaosDraft {
  enabled: boolean;
  chaos_error_rate: number;
  chaos_latency_ms: number;
  chaos_force_status: string;
}

interface PolicyDraft {
  strategy: string;
  primary_provider: string;
  cache_enabled: boolean;
  semantic_threshold: number;
  pii_mode: string;
  block_injections: boolean;
}

const STRATEGIES = [
  "priority",
  "lowest_latency",
  "lowest_cost",
  "weighted_canary",
] as const;

const PROVIDERS = ["groq", "openai", "anthropic", "mock"] as const;

function circuitTone(state: string): string {
  const s = state.toLowerCase();
  if (s === "closed") return "emerald";
  if (s === "half_open" || s === "half-open") return "amber";
  return "rose";
}

export function RoutingChaosLab() {
  const [providers, setProviders] = useState<ProviderHealthRead[]>([]);
  const [policies, setPolicies] = useState<RoutingPolicyRead[]>([]);
  const [chaosDrafts, setChaosDrafts] = useState<Record<string, ChaosDraft>>({});
  const [policyDrafts, setPolicyDrafts] = useState<Record<string, PolicyDraft>>({});
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [newSlug, setNewSlug] = useState("");
  const [newName, setNewName] = useState("");
  const [newStrategy, setNewStrategy] = useState("priority");
  const [newPrimary, setNewPrimary] = useState("groq");

  const loadAll = useCallback(async () => {
    try {
      setError(null);
      const [provList, polList] = await Promise.all([
        fetchProviders(),
        fetchPolicies(),
      ]);
      setProviders(provList);
      setPolicies(polList);

      const nextChaos: Record<string, ChaosDraft> = {};
      for (const p of provList) {
        nextChaos[p.provider] = {
          enabled: p.enabled,
          chaos_error_rate: p.chaos_error_rate,
          chaos_latency_ms: p.chaos_latency_ms,
          chaos_force_status:
            p.chaos_force_status === null ? "" : String(p.chaos_force_status),
        };
      }
      setChaosDrafts(nextChaos);

      const nextPol: Record<string, PolicyDraft> = {};
      for (const pol of polList) {
        nextPol[pol.slug] = {
          strategy: pol.strategy,
          primary_provider: pol.primary_provider,
          cache_enabled: pol.cache_enabled,
          semantic_threshold: pol.semantic_threshold,
          pii_mode: pol.pii_mode,
          block_injections: pol.block_injections,
        };
      }
      setPolicyDrafts(nextPol);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load routing state");
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSaveChaos = async (provider: string) => {
    const draft = chaosDrafts[provider];
    if (!draft) return;
    try {
      setBusyKey(`chaos:${provider}`);
      setError(null);
      await updateProviderChaos(provider, {
        enabled: draft.enabled,
        chaos_error_rate: draft.chaos_error_rate,
        chaos_latency_ms: draft.chaos_latency_ms,
        chaos_force_status: draft.chaos_force_status
          ? Number(draft.chaos_force_status)
          : null,
      });
      setNotice(`Updated chaos configuration for ${provider}.`);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update chaos");
    } finally {
      setBusyKey(null);
    }
  };

  const handleTripCircuit = async (provider: string) => {
    try {
      setBusyKey(`trip:${provider}`);
      setError(null);
      await tripProviderCircuit(provider);
      setNotice(`Tripped circuit breaker for ${provider} -> OPEN.`);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to trip circuit");
    } finally {
      setBusyKey(null);
    }
  };

  const handleResetCircuit = async (provider: string) => {
    try {
      setBusyKey(`reset:${provider}`);
      setError(null);
      await resetProviderCircuit(provider);
      setNotice(`Reset circuit breaker for ${provider} -> CLOSED.`);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reset circuit");
    } finally {
      setBusyKey(null);
    }
  };

  const handleSavePolicy = async (slug: string) => {
    const draft = policyDrafts[slug];
    if (!draft) return;
    try {
      setBusyKey(`policy:${slug}`);
      setError(null);
      await updatePolicy(slug, {
        strategy: draft.strategy,
        primary_provider: draft.primary_provider,
        cache_enabled: draft.cache_enabled,
        semantic_threshold: draft.semantic_threshold,
        pii_mode: draft.pii_mode,
        block_injections: draft.block_injections,
      });
      setNotice(`Saved routing policy "${slug}".`);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update policy");
    } finally {
      setBusyKey(null);
    }
  };

  const handleCreatePolicy = async () => {
    if (!newSlug.trim() || !newName.trim()) {
      setError("Policy slug and name are required.");
      return;
    }
    try {
      setBusyKey("policy:new");
      setError(null);
      await createPolicy({
        slug: newSlug.trim().toLowerCase(),
        name: newName.trim(),
        strategy: newStrategy,
        primary_provider: newPrimary,
        fallback_chain: ["groq", "openai", "anthropic", "mock"],
      });
      setNewSlug("");
      setNewName("");
      setNotice("Created new routing policy.");
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create policy");
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <>
      {error && <div className="ops-alert error">{error}</div>}
      {notice && <div className="ops-alert success">{notice}</div>}

      <div className="ops-card">
        <div className="ops-card-header">
          <h2 className="ops-card-title">
            <Flame size={14} className="text-amber" />
            Provider Circuit Breakers & Chaos Fault Injection
          </h2>
          <button type="button" className="ops-btn sm" onClick={() => void loadAll()}>
            <RefreshCw size={13} />
            Sync Health
          </button>
        </div>

        <div className="ops-grid-2">
          {providers.map((p) => {
            const draft = chaosDrafts[p.provider] ?? {
              enabled: p.enabled,
              chaos_error_rate: p.chaos_error_rate,
              chaos_latency_ms: p.chaos_latency_ms,
              chaos_force_status:
                p.chaos_force_status === null ? "" : String(p.chaos_force_status),
            };
            return (
              <div
                key={p.provider}
                style={{
                  background: "var(--bg-input)",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "var(--radius-md)",
                  padding: "14px",
                  display: "flex",
                  flexDirection: "column",
                  gap: "12px",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: "8px",
                  }}
                >
                  <div>
                    <div className="mono" style={{ fontWeight: 700, fontSize: "14px" }}>
                      {p.display_name}{" "}
                      <span className="text-muted" style={{ fontSize: "11px" }}>
                        ({p.provider})
                      </span>
                    </div>
                    <div className="mono text-muted" style={{ fontSize: "11px" }}>
                      model: {p.default_model} · ewma: {p.ewma_latency_ms.toFixed(1)}ms
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: "6px", alignItems: "center" }}>
                    <span className={`ops-badge ${circuitTone(p.circuit_state)}`}>
                      {p.circuit_state}
                    </span>
                    <span className={`ops-badge ${p.live_key_configured ? "cyan" : "slate"}`}>
                      {p.live_key_configured ? "live key" : "sim mode"}
                    </span>
                  </div>
                </div>

                <div className="mono text-secondary" style={{ fontSize: "11px", display: "flex", gap: "14px" }}>
                  <span>success: <strong className="text-emerald">{p.success_count}</strong></span>
                  <span>failures: <strong className="text-rose">{p.failure_count}</strong></span>
                  <span>weight: <strong>{p.weight}</strong></span>
                </div>

                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "1fr 1fr",
                    gap: "10px",
                  }}
                >
                  <div className="ops-field">
                    <label>
                      Chaos Error Rate ({Math.round(draft.chaos_error_rate * 100)}%)
                    </label>
                    <input
                      type="range"
                      className="ops-range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={draft.chaos_error_rate}
                      onChange={(e) =>
                        setChaosDrafts((prev) => ({
                          ...prev,
                          [p.provider]: {
                            ...draft,
                            chaos_error_rate: Number(e.target.value),
                          },
                        }))
                      }
                    />
                  </div>

                  <div className="ops-field">
                    <label>Injected Latency (ms)</label>
                    <input
                      type="number"
                      className="ops-input mono"
                      min={0}
                      max={10000}
                      step={50}
                      value={draft.chaos_latency_ms}
                      onChange={(e) =>
                        setChaosDrafts((prev) => ({
                          ...prev,
                          [p.provider]: {
                            ...draft,
                            chaos_latency_ms: Math.max(0, Number(e.target.value) || 0),
                          },
                        }))
                      }
                    />
                  </div>
                </div>

                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "1fr auto",
                    gap: "10px",
                    alignItems: "end",
                  }}
                >
                  <div className="ops-field">
                    <label>Force HTTP Fault</label>
                    <select
                      className="ops-select mono"
                      value={draft.chaos_force_status}
                      onChange={(e) =>
                        setChaosDrafts((prev) => ({
                          ...prev,
                          [p.provider]: {
                            ...draft,
                            chaos_force_status: e.target.value,
                          },
                        }))
                      }
                    >
                      <option value="">None (Probabilistic)</option>
                      <option value="429">429 Too Many Requests</option>
                      <option value="500">500 Internal Server Error</option>
                      <option value="502">502 Bad Gateway</option>
                      <option value="503">503 Service Unavailable</option>
                    </select>
                  </div>

                  <label
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "6px",
                      fontSize: "12px",
                      paddingBottom: "8px",
                    }}
                  >
                    <input
                      type="checkbox"
                      checked={draft.enabled}
                      onChange={(e) =>
                        setChaosDrafts((prev) => ({
                          ...prev,
                          [p.provider]: {
                            ...draft,
                            enabled: e.target.checked,
                          },
                        }))
                      }
                    />
                    Enabled
                  </label>
                </div>

                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="ops-btn primary sm"
                    disabled={busyKey === `chaos:${p.provider}`}
                    onClick={() => void handleSaveChaos(p.provider)}
                  >
                    <Save size={12} />
                    Apply Chaos
                  </button>
                  <button
                    type="button"
                    className="ops-btn danger sm"
                    disabled={busyKey === `trip:${p.provider}`}
                    onClick={() => void handleTripCircuit(p.provider)}
                  >
                    <ZapOff size={12} />
                    Trip Circuit
                  </button>
                  <button
                    type="button"
                    className="ops-btn emerald sm"
                    disabled={busyKey === `reset:${p.provider}`}
                    onClick={() => void handleResetCircuit(p.provider)}
                  >
                    <RotateCcw size={12} />
                    Reset Circuit
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      <div className="ops-card">
        <div className="ops-card-header">
          <h2 className="ops-card-title">
            <GitBranch size={14} className="text-cyan" />
            Routing Policies & Failover Strategies
          </h2>
          <span className="ops-badge cyan">{policies.length} active policies</span>
        </div>

        <div className="ops-table-wrap">
          <table className="ops-table">
            <thead>
              <tr>
                <th>Policy Slug</th>
                <th>Strategy</th>
                <th>Primary</th>
                <th>Cache / Threshold</th>
                <th>PII Mode</th>
                <th>Firewall</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {policies.map((pol) => {
                const draft = policyDrafts[pol.slug] ?? {
                  strategy: pol.strategy,
                  primary_provider: pol.primary_provider,
                  cache_enabled: pol.cache_enabled,
                  semantic_threshold: pol.semantic_threshold,
                  pii_mode: pol.pii_mode,
                  block_injections: pol.block_injections,
                };
                return (
                  <tr key={pol.id}>
                    <td>
                      <div className="mono text-cyan" style={{ fontWeight: 600 }}>
                        {pol.slug}
                      </div>
                      <div className="text-muted" style={{ fontSize: "11px" }}>
                        {pol.name}
                      </div>
                    </td>
                    <td>
                      <select
                        className="ops-select mono"
                        value={draft.strategy}
                        onChange={(e) =>
                          setPolicyDrafts((prev) => ({
                            ...prev,
                            [pol.slug]: { ...draft, strategy: e.target.value },
                          }))
                        }
                      >
                        {STRATEGIES.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        className="ops-select mono"
                        value={draft.primary_provider}
                        onChange={(e) =>
                          setPolicyDrafts((prev) => ({
                            ...prev,
                            [pol.slug]: { ...draft, primary_provider: e.target.value },
                          }))
                        }
                      >
                        {PROVIDERS.map((prov) => (
                          <option key={prov} value={prov}>
                            {prov}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                        <input
                          type="checkbox"
                          checked={draft.cache_enabled}
                          onChange={(e) =>
                            setPolicyDrafts((prev) => ({
                              ...prev,
                              [pol.slug]: { ...draft, cache_enabled: e.target.checked },
                            }))
                          }
                        />
                        <span className="mono" style={{ fontSize: "11.5px" }}>
                          sim {draft.semantic_threshold.toFixed(2)}
                        </span>
                      </div>
                    </td>
                    <td>
                      <select
                        className="ops-select mono"
                        value={draft.pii_mode}
                        onChange={(e) =>
                          setPolicyDrafts((prev) => ({
                            ...prev,
                            [pol.slug]: { ...draft, pii_mode: e.target.value },
                          }))
                        }
                      >
                        <option value="vault_rehydrate">vault_rehydrate</option>
                        <option value="redact">redact</option>
                        <option value="off">off</option>
                      </select>
                    </td>
                    <td>
                      <label style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "12px" }}>
                        <input
                          type="checkbox"
                          checked={draft.block_injections}
                          onChange={(e) =>
                            setPolicyDrafts((prev) => ({
                              ...prev,
                              [pol.slug]: {
                                ...draft,
                                block_injections: e.target.checked,
                              },
                            }))
                          }
                        />
                        Block
                      </label>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="ops-btn primary sm"
                        disabled={busyKey === `policy:${pol.slug}`}
                        onClick={() => void handleSavePolicy(pol.slug)}
                      >
                        <Save size={12} />
                        Save
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div
          style={{
            marginTop: "16px",
            paddingTop: "14px",
            borderTop: "1px solid var(--border-subtle)",
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))",
            gap: "10px",
            alignItems: "end",
          }}
        >
          <div className="ops-field">
            <label>New Policy Slug</label>
            <input
              className="ops-input mono"
              placeholder="canary-v2"
              value={newSlug}
              onChange={(e) => setNewSlug(e.target.value)}
            />
          </div>
          <div className="ops-field">
            <label>Display Name</label>
            <input
              className="ops-input"
              placeholder="Canary Production"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
            />
          </div>
          <div className="ops-field">
            <label>Strategy</label>
            <select
              className="ops-select mono"
              value={newStrategy}
              onChange={(e) => setNewStrategy(e.target.value)}
            >
              {STRATEGIES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>
          <div className="ops-field">
            <label>Primary Provider</label>
            <select
              className="ops-select mono"
              value={newPrimary}
              onChange={(e) => setNewPrimary(e.target.value)}
            >
              {PROVIDERS.map((prov) => (
                <option key={prov} value={prov}>
                  {prov}
                </option>
              ))}
            </select>
          </div>
          <button
            type="button"
            className="ops-btn emerald"
            disabled={busyKey === "policy:new"}
            onClick={() => void handleCreatePolicy()}
          >
            <Plus size={14} />
            Create Policy
          </button>
        </div>

        <div className="mono text-muted" style={{ fontSize: "11px", marginTop: "10px", display: "flex", alignItems: "center", gap: "6px" }}>
          <AlertTriangle size={12} className="text-amber" />
          Tip: Trip the primary provider circuit or set 100% chaos error rate, then run a query in Stream Playground to observe live automatic failover.
        </div>
      </div>
    </>
  );
}
