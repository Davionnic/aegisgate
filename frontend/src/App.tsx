import { useCallback, useEffect, useState } from "react";
import { subscribeLiveEvents, type StreamConnectionState } from "./api/client";
import { SidebarShell } from "./components/SidebarShell";
import { CommandCenter } from "./pages/CommandCenter";
import { FinOpsKeys } from "./pages/FinOpsKeys";
import { FirewallLab } from "./pages/FirewallLab";
import { RoutingChaosLab } from "./pages/RoutingChaosLab";
import { StreamPlayground } from "./pages/StreamPlayground";
import { TraceExplorer } from "./pages/TraceExplorer";
import type { LiveTelemetryEvent, NavTabId } from "./types/gateway";

export function App() {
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
        <span className="ops-badge cyan mono">
          CONTROL PLANE // v1.0
        </span>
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

export default App;
