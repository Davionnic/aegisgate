import { useCallback, useEffect, useState } from "react";
import { checkControlPlaneSession, setControlPlaneToken, subscribeLiveEvents, type StreamConnectionState } from "./api/client";
import { SidebarShell } from "./components/SidebarShell";
import { CommandCenter } from "./pages/CommandCenter";
import { FinOpsKeys } from "./pages/FinOpsKeys";
import { FirewallLab } from "./pages/FirewallLab";
import { RoutingChaosLab } from "./pages/RoutingChaosLab";
import { StreamPlayground } from "./pages/StreamPlayground";
import { TraceExplorer } from "./pages/TraceExplorer";
import type { LiveTelemetryEvent, NavTabId } from "./types/gateway";

function Dashboard({ onSignOut }: { onSignOut?: () => void }) {
  const [activeTab, setActiveTab] = useState<NavTabId>("command");
  const [streamState, setStreamState] = useState<StreamConnectionState>("connecting");
  const [liveEvents, setLiveEvents] = useState<LiveTelemetryEvent[]>([]);
  const [inspectedTraceId, setInspectedTraceId] = useState<string | null>(null);

  useEffect(() => {
    const unsubscribe = subscribeLiveEvents(
      (event) => {
        setLiveEvents((prev) => [event, ...prev].slice(0, 40));
      },
      (state) => {
        setStreamState(state);
      },
    );
    return unsubscribe;
  }, []);

  const handleInspectTrace = useCallback((traceId: string) => {
    setInspectedTraceId(traceId);
    setActiveTab("traces");
  }, []);

  const handleClearInspectedTrace = useCallback(() => {
    setInspectedTraceId(null);
  }, []);

  return (
    <SidebarShell
      activeTab={activeTab}
      onSelectTab={setActiveTab}
      streamState={streamState}
      liveEventCount={liveEvents.length}
      headerActions={
        <>
          <span className="ops-badge cyan mono">CONTROL PLANE // v1.0</span>
          {onSignOut && <button type="button" className="ops-btn sm" onClick={onSignOut}>Sign out</button>}
        </>
      }
    >
      {activeTab === "command" && (
        <CommandCenter
          liveEvents={liveEvents}
          onInspectTrace={handleInspectTrace}
        />
      )}
      {activeTab === "traces" && (
        <TraceExplorer
          initialTraceId={inspectedTraceId}
          onClearInitialTrace={handleClearInspectedTrace}
        />
      )}
      {activeTab === "playground" && (
        <StreamPlayground onInspectTrace={handleInspectTrace} />
      )}
      {activeTab === "chaos" && <RoutingChaosLab />}
      {activeTab === "firewall" && <FirewallLab />}
      {activeTab === "finops" && <FinOpsKeys />}
    </SidebarShell>
  );
}

export function App() {
  const [session, setSession] = useState<"checking" | "locked" | "open" | "protected">("checking");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let active = true;
    checkControlPlaneSession().then((result) => {
      if (active) setSession(result.auth_required ? "protected" : "open");
    }).catch(() => {
      if (active) setSession("locked");
    });
    return () => { active = false; };
  }, []);

  if (session === "open" || session === "protected") {
    return <Dashboard onSignOut={session === "protected" ? () => {
      setControlPlaneToken("");
      setSession("locked");
    } : undefined} />;
  }
  return (
    <main className="ops-content" style={{ maxWidth: "32rem", margin: "4rem auto" }}>
      <h1>AegisGate Control Plane</h1>
      {session === "checking" ? <p>Connecting to gateway…</p> : (
        <form onSubmit={async (event) => {
          event.preventDefault();
          setSubmitting(true);
          setError("");
          setControlPlaneToken(password);
          try {
            const result = await checkControlPlaneSession();
            if (!result.auth_required) setControlPlaneToken("");
            setPassword("");
            setSession(result.auth_required ? "protected" : "open");
          } catch (err) {
            setControlPlaneToken("");
            setError(err instanceof Error ? err.message : "Unable to connect to gateway");
          } finally {
            setSubmitting(false);
          }
        }}>
          <p>Enter the administrator bearer token to access the control plane, or retry without a token for a local demo.</p>
          <label htmlFor="admin-token">Administrator token</label>
          <input id="admin-token" className="ops-input mono" type="password" autoComplete="off" value={password} onChange={(event) => setPassword(event.target.value)} />
          <button type="submit" className="ops-btn primary" disabled={submitting}>{submitting ? "Connecting…" : "Connect"}</button>
          {error && <p role="alert">{error}</p>}
        </form>
      )}
    </main>
  );
}

export default App;
