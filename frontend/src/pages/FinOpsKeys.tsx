import { useCallback, useEffect, useState } from "react";
import { Building2, Copy, KeyRound, Plus, Power, RefreshCw } from "lucide-react";
import {
  createTenant,
  createVirtualKey,
  fetchPolicies,
  fetchTenants,
  fetchVirtualKeys,
  rotateVirtualKey,
  toggleVirtualKey,
} from "../api/client";
import type {
  RoutingPolicyRead,
  TenantRead,
  VirtualKeyRead,
} from "../types/gateway";

export function FinOpsKeys() {
  const [tenants, setTenants] = useState<TenantRead[]>([]);
  const [keys, setKeys] = useState<VirtualKeyRead[]>([]);
  const [policies, setPolicies] = useState<RoutingPolicyRead[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [mintedKey, setMintedKey] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [rotatingKey, setRotatingKey] = useState<string | null>(null);

  // Tenant form
  const [tenantName, setTenantName] = useState("");
  const [tenantSlug, setTenantSlug] = useState("");
  const [tenantBudget, setTenantBudget] = useState(100);

  // Key form
  const [keyTenantId, setKeyTenantId] = useState("");
  const [keyName, setKeyName] = useState("");
  const [keyRpm, setKeyRpm] = useState(60);
  const [keyTpm, setKeyTpm] = useState(60000);
  const [keyBudget, setKeyBudget] = useState(25);
  const [keyPolicy, setKeyPolicy] = useState("balanced-prod");

  const loadAll = useCallback(async () => {
    try {
      setError(null);
      const [tList, kList, pList] = await Promise.all([
        fetchTenants(),
        fetchVirtualKeys(),
        fetchPolicies(),
      ]);
      setTenants(tList);
      setKeys(kList);
      setPolicies(pList);
      if (tList.length > 0) {
        setKeyTenantId((prev) => prev || tList[0].id);
      }
      if (pList.length > 0) {
        setKeyPolicy((prev) => prev || pList[0].slug);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load FinOps data");
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreateTenant = async () => {
    if (!tenantName.trim() || !tenantSlug.trim()) {
      setError("Tenant name and slug are required.");
      return;
    }
    try {
      setError(null);
      await createTenant({
        name: tenantName.trim(),
        slug: tenantSlug.trim().toLowerCase(),
        monthly_budget_usd: tenantBudget,
      });
      setTenantName("");
      setTenantSlug("");
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create tenant");
    }
  };

  const handleCreateKey = async () => {
    if (!keyTenantId || !keyName.trim()) {
      setError("Select a tenant and enter a key name.");
      return;
    }
    try {
      setError(null);
      const created = await createVirtualKey({
        tenant_id: keyTenantId,
        name: keyName.trim(),
        scopes: ["chat", "telemetry:read"],
        rpm_limit: keyRpm,
        tpm_limit: keyTpm,
        monthly_budget_usd: keyBudget,
        default_policy_slug: keyPolicy,
      });
      setMintedKey(created.raw_key);
      setCopied(false);
      setKeyName("");
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to mint virtual key");
    }
  };

  const handleToggleKey = async (keyId: string) => {
    try {
      setError(null);
      await toggleVirtualKey(keyId);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to toggle key");
    }
  };

  const handleRotateKey = async (key: VirtualKeyRead) => {
    if (!window.confirm(
      "Rotate " + key.name + "? Its old secret will stop working for new requests. " +
      "The new secret will be shown once; limits, spend and activation status stay the same."
    )) return;
    setRotatingKey(key.id);
    try {
      setError(null);
      const rotated = await rotateVirtualKey(key.id);
      setMintedKey(rotated.raw_key);
      setCopied(false);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to rotate key");
    } finally {
      setRotatingKey(null);
    }
  };

  const handleCopyKey = async () => {
    if (!mintedKey) return;
    try {
      await navigator.clipboard.writeText(mintedKey);
      setCopied(true);
    } catch {
      // Clipboard API unavailable
    }
  };

  const tenantMap = new Map(tenants.map((t) => [t.id, t]));

  return (
    <>
      {error && <div className="ops-alert error">{error}</div>}

      {mintedKey && (
        <div className="ops-alert success" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
          <div className="mono">
            ONE-TIME VIRTUAL KEY (COPY NOW): <strong>{mintedKey}</strong>
          </div>
          <button type="button" className="ops-btn sm emerald" onClick={() => void handleCopyKey()}>
            <Copy size={12} />
            {copied ? "Copied!" : "Copy Key"}
          </button>
        </div>
      )}

      <div className="ops-card">
        <div className="ops-card-header">
          <h2 className="ops-card-title">
            <Building2 size={14} className="text-cyan" />
            Tenant Workspaces & Monthly Budgets
          </h2>
          <button type="button" className="ops-btn sm" onClick={() => void loadAll()}>
            <RefreshCw size={13} />
            Refresh
          </button>
        </div>

        <div className="ops-table-wrap">
          <table className="ops-table">
            <thead>
              <tr>
                <th>Tenant</th>
                <th>Slug</th>
                <th>Spent / Budget</th>
                <th>Utilization</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {tenants.map((tenant) => {
                const pct =
                  tenant.monthly_budget_usd > 0
                    ? Math.min(100, (tenant.spent_usd / tenant.monthly_budget_usd) * 100)
                    : 0;
                const fill =
                  pct > 85 ? "#f43f5e" : pct > 60 ? "#f59e0b" : "#10b981";
                return (
                  <tr key={tenant.id}>
                    <td style={{ fontWeight: 600 }}>{tenant.name}</td>
                    <td className="mono text-cyan">{tenant.slug}</td>
                    <td className="mono">
                      ${tenant.spent_usd.toFixed(4)} / ${tenant.monthly_budget_usd.toFixed(2)}
                    </td>
                    <td style={{ minWidth: "160px" }}>
                      <div className="ops-meter">
                        <div
                          className="ops-meter-fill"
                          style={{ width: `${pct}%`, background: fill }}
                        />
                      </div>
                      <div className="mono text-muted" style={{ fontSize: "10.5px", marginTop: "3px" }}>
                        {pct.toFixed(1)}%
                      </div>
                    </td>
                    <td>
                      <span className={`ops-badge ${tenant.is_active ? "emerald" : "rose"}`}>
                        {tenant.is_active ? "active" : "disabled"}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div
          style={{
            marginTop: "14px",
            paddingTop: "14px",
            borderTop: "1px solid var(--border-subtle)",
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
            gap: "10px",
            alignItems: "end",
          }}
        >
          <div className="ops-field">
            <label>New Tenant Name</label>
            <input
              className="ops-input"
              placeholder="Platform Engineering"
              value={tenantName}
              onChange={(e) => setTenantName(e.target.value)}
            />
          </div>
          <div className="ops-field">
            <label>Slug</label>
            <input
              className="ops-input mono"
              placeholder="platform-eng"
              value={tenantSlug}
              onChange={(e) => setTenantSlug(e.target.value)}
            />
          </div>
          <div className="ops-field">
            <label>Monthly Budget (USD)</label>
            <input
              type="number"
              className="ops-input mono"
              min={1}
              value={tenantBudget}
              onChange={(e) => setTenantBudget(Number(e.target.value) || 10)}
            />
          </div>
          <button
            type="button"
            className="ops-btn primary"
            onClick={() => void handleCreateTenant()}
          >
            <Plus size={14} />
            Create Tenant
          </button>
        </div>
      </div>

      <div className="ops-card">
        <div className="ops-card-header">
          <h2 className="ops-card-title">
            <KeyRound size={14} className="text-emerald" />
            Virtual API Keys & Rate Limits ({keys.length})
          </h2>
        </div>

        <div className="ops-table-wrap">
          <table className="ops-table">
            <thead>
              <tr>
                <th>Key Name / Prefix</th>
                <th>Tenant</th>
                <th>Policy</th>
                <th>RPM / TPM</th>
                <th>Spend / Cap</th>
                <th>Status</th>
                <th>Control</th>
              </tr>
            </thead>
            <tbody>
              {keys.map((key) => {
                const owner = tenantMap.get(key.tenant_id);
                return (
                  <tr key={key.id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{key.name}</div>
                      <div className="mono text-muted" style={{ fontSize: "11px" }}>
                        {key.key_prefix}••••••••
                      </div>
                    </td>
                    <td className="mono text-secondary">
                      {owner ? owner.slug : key.tenant_id.slice(0, 8)}
                    </td>
                    <td className="mono text-cyan">{key.default_policy_slug}</td>
                    <td className="mono">
                      {key.rpm_limit} rpm / {key.tpm_limit.toLocaleString()} tpm
                    </td>
                    <td className="mono">
                      ${key.spent_usd.toFixed(4)} / ${key.monthly_budget_usd.toFixed(2)}
                    </td>
                    <td>
                      <span className={`ops-badge ${key.is_active ? "emerald" : "rose"}`}>
                        {key.is_active ? "active" : "revoked"}
                      </span>
                    </td>
                    <td style={{ display: "flex", flexWrap: "wrap", gap: "6px" }}>
                      <button
                        type="button"
                        className="ops-btn sm"
                        disabled={rotatingKey !== null}
                        onClick={() => void handleRotateKey(key)}
                      >
                        <RefreshCw size={12} />
                        {rotatingKey === key.id ? "Rotating..." : "Rotate"}
                      </button>
                      <button
                        type="button"
                        className={`ops-btn sm ${key.is_active ? "danger" : "emerald"}`}
                        disabled={rotatingKey !== null}
                        onClick={() => void handleToggleKey(key.id)}
                      >
                        <Power size={12} />
                        {key.is_active ? "Revoke" : "Activate"}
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
            marginTop: "14px",
            paddingTop: "14px",
            borderTop: "1px solid var(--border-subtle)",
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
            gap: "10px",
            alignItems: "end",
          }}
        >
          <div className="ops-field">
            <label>Tenant</label>
            <select
              className="ops-select mono"
              value={keyTenantId}
              onChange={(e) => setKeyTenantId(e.target.value)}
            >
              {tenants.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.slug}
                </option>
              ))}
            </select>
          </div>
          <div className="ops-field">
            <label>Key Label</label>
            <input
              className="ops-input"
              placeholder="checkout-service"
              value={keyName}
              onChange={(e) => setKeyName(e.target.value)}
            />
          </div>
          <div className="ops-field">
            <label>Default Policy</label>
            <select
              className="ops-select mono"
              value={keyPolicy}
              onChange={(e) => setKeyPolicy(e.target.value)}
            >
              {policies.map((p) => (
                <option key={p.slug} value={p.slug}>
                  {p.slug}
                </option>
              ))}
            </select>
          </div>
          <div className="ops-field">
            <label>RPM Limit</label>
            <input
              type="number"
              className="ops-input mono"
              min={1}
              value={keyRpm}
              onChange={(e) => setKeyRpm(Number(e.target.value) || 60)}
            />
          </div>
          <div className="ops-field">
            <label>TPM Limit</label>
            <input
              type="number"
              className="ops-input mono"
              min={100}
              step={1000}
              value={keyTpm}
              onChange={(e) => setKeyTpm(Number(e.target.value) || 60000)}
            />
          </div>
          <div className="ops-field">
            <label>Budget (USD)</label>
            <input
              type="number"
              className="ops-input mono"
              min={1}
              value={keyBudget}
              onChange={(e) => setKeyBudget(Number(e.target.value) || 25)}
            />
          </div>
          <button
            type="button"
            className="ops-btn emerald"
            disabled={rotatingKey !== null}
            onClick={() => void handleCreateKey()}
          >
            <KeyRound size={14} />
            Mint Virtual Key
          </button>
        </div>
      </div>
    </>
  );
}
