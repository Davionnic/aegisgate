import type { ReactNode } from "react";
import {
  Activity,
  GitBranch,
  KeyRound,
  ListTree,
  Shield,
  ShieldAlert,
  Terminal,
} from "lucide-react";
import type { StreamConnectionState } from "../api/client";
import type { NavTabId } from "../types/gateway";

interface SidebarShellProps {
  activeTab: NavTabId;
  onSelectTab: (tab: NavTabId) => void;
  streamState: StreamConnectionState;
  liveEventCount: number;
  headerActions?: ReactNode;
  children: ReactNode;
}

interface NavItem {
  id: NavTabId;
  label: string;
  subtitle: string;
  section: "OBSERVABILITY" | "CONTROL PLANE";
  icon: typeof Activity;
}

const NAV_ITEMS: NavItem[] = [
  {
    id: "command",
    label: "Command Center",
    subtitle: "Real-time gateway telemetry, cache savings, and provider matrix",
    section: "OBSERVABILITY",
    icon: Activity,
  },
  {
    id: "traces",
    label: "Trace Explorer",
    subtitle: "Distributed request logs and millisecond span waterfalls",
    section: "OBSERVABILITY",
    icon: ListTree,
  },
  {
    id: "playground",
    label: "Stream Playground",
    subtitle: "Live OpenAI-compatible SSE streaming with X-Aegis-* telemetry",
    section: "OBSERVABILITY",
    icon: Terminal,
  },
  {
    id: "chaos",
    label: "Routing & Chaos Lab",
    subtitle: "Circuit breakers, fault injection, and dynamic routing policies",
    section: "CONTROL PLANE",
    icon: GitBranch,
  },
  {
    id: "firewall",
    label: "Firewall & PII Vault",
    subtitle: "Prompt-injection detection and reversible PII tokenization sandbox",
    section: "CONTROL PLANE",
    icon: ShieldAlert,
  },
  {
    id: "finops",
    label: "FinOps & Virtual Keys",
    subtitle: "Multi-tenant budget governance, rate limits, and virtual API keys",
    section: "CONTROL PLANE",
    icon: KeyRound,
  },
];

export function SidebarShell({
  activeTab,
  onSelectTab,
  streamState,
  liveEventCount,
  headerActions,
  children,
}: SidebarShellProps) {
  const current = NAV_ITEMS.find((item) => item.id === activeTab) ?? NAV_ITEMS[0];

  const renderSection = (section: "OBSERVABILITY" | "CONTROL PLANE") => (
    <>
      <div className="ops-nav-label">{section}</div>
      {NAV_ITEMS.filter((item) => item.section === section).map((item) => {
        const Icon = item.icon;
        const isActive = item.id === activeTab;
        return (
          <button
            key={item.id}
            type="button"
            className={`ops-nav-btn ${isActive ? "active" : ""}`}
            onClick={() => onSelectTab(item.id)}
          >
            <Icon size={16} />
            <span>{item.label}</span>
          </button>
        );
      })}
    </>
  );

  return (
    <div className="ops-shell">
      <aside className="ops-sidebar">
        <div className="ops-brand">
          <div className="ops-brand-mark">
            <Shield size={18} />
          </div>
          <div>
            <div className="ops-brand-title">AegisGate</div>
            <div className="ops-brand-sub">AI Gateway Ops</div>
          </div>
        </div>

        <nav className="ops-nav">
          {renderSection("OBSERVABILITY")}
          {renderSection("CONTROL PLANE")}
        </nav>

        <div className="ops-sidebar-footer">
          <div className="ops-status-row">
            <span>
              <span className={`ops-pulse-dot ${streamState}`} />
              SSE TELEMETRY
            </span>
            <span className="mono">{streamState.toUpperCase()}</span>
          </div>
          <div className="ops-status-row">
            <span>LIVE EVENTS</span>
            <span className="mono text-cyan">{liveEventCount}</span>
          </div>
        </div>
      </aside>

      <div className="ops-main">
        <header className="ops-topbar">
          <div>
            <h1 className="ops-topbar-title">{current.label}</h1>
            <p className="ops-topbar-sub">{current.subtitle}</p>
          </div>
          <div className="ops-topbar-actions">{headerActions}</div>
        </header>
        <main className="ops-content">{children}</main>
      </div>
    </div>
  );
}
