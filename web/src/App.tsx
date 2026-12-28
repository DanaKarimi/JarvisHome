import { useCallback, useEffect, useState } from "react";
import {
  Clock,
  LogOut,
  MessageSquare,
  Moon,
  Radar,
  Shield,
  ShieldAlert,
  Sparkles,
  Users,
  Wifi,
  WifiOff,
} from "lucide-react";
import { AdminView } from "./components/AdminView";
import { AmbientKioskOverlay } from "./components/AmbientKioskOverlay";
import { AuthScreen } from "./components/AuthScreen";
import { ChatView } from "./components/ChatView";
import { FamilyTasksView } from "./components/FamilyTasksView";
import { FloorplanWorkspace } from "./components/FloorplanWorkspace";
import { RoutinesView } from "./components/RoutinesView";
import {
  fetchDashboardOverview,
  fetchMe,
  getStoredToken,
  resolveApproval,
  setStoredToken,
} from "./lib/api";
import { connectRadarSocket } from "./lib/socket";
import type {
  AnomalyAlert,
  ApprovalRequest,
  FloorplanRecord,
  HouseholdEvent,
  IoTDevice,
  UserProfile,
} from "./types";

type NavTab = "radar" | "chat" | "routines" | "family" | "admin";

const IDLE_TIMEOUT_MS = 2 * 60 * 1000; // 2 minutes

function UnifiedDashboard({
  token,
  user,
  onLogout,
}: {
  token: string;
  user: UserProfile;
  onLogout: () => void;
}) {
  const isKiosk = user.role === "kiosk";
  const isAdmin = user.role === "admin";

  const [activeTab, setActiveTab] = useState<NavTab>("radar");
  const [ambientOpen, setAmbientOpen] = useState<boolean>(isKiosk);
  const [autoIdleEnabled, setAutoIdleEnabled] = useState<boolean>(isKiosk);
  const [socketConnected, setSocketConnected] = useState(false);

  const [devices, setDevices] = useState<IoTDevice[]>([]);
  const [events, setEvents] = useState<HouseholdEvent[]>([]);
  const [pendingApprovals, setPendingApprovals] = useState<ApprovalRequest[]>([]);
  const [anomalies, setAnomalies] = useState<AnomalyAlert[]>([]);
  const [latestFloorplanPush, setLatestFloorplanPush] = useState<FloorplanRecord | null>(null);
  const [boardRevision, setBoardRevision] = useState(0);
  const [relayRevision, setRelayRevision] = useState(0);
  const [ambientRefreshSignal, setAmbientRefreshSignal] = useState(0);

  const hydratePersonalOverview = useCallback(async () => {
    if (isKiosk) return;
    try {
      const overview = await fetchDashboardOverview();
      setPendingApprovals(overview.pending_approvals || []);
      if (overview.household_events?.length) {
        setEvents(overview.household_events);
      }
    } catch {
      // ignore transient errors; individual views show feedback
    }
  }, [isKiosk]);

  useEffect(() => {
    void hydratePersonalOverview();
  }, [hydratePersonalOverview]);

  // Unified Socket.IO subscription shared across all dashboard views
  useEffect(() => {
    const socket = connectRadarSocket(token, {
      onStatusChange: (connected) => setSocketConnected(connected),
      onDeviceStateUpdated: (updatedDev) => {
        setDevices((prev) => {
          const exists = prev.some((d) => d.device_key === updatedDev.device_key);
          if (!exists) return [...prev, updatedDev];
          return prev.map((d) =>
            d.device_key === updatedDev.device_key ? { ...d, ...updatedDev } : d,
          );
        });
        setAmbientRefreshSignal((n) => n + 1);
      },
      onHouseholdEvent: (ev) => {
        setEvents((prev) => [ev, ...prev].slice(0, 30));
        setAmbientRefreshSignal((n) => n + 1);
      },
      onFloorplanUpdated: (fp) => {
        setLatestFloorplanPush(fp);
      },
      onApprovalRequired: (req) => {
        setPendingApprovals((prev) =>
          prev.some((p) => p.id === req.id) ? prev : [req, ...prev],
        );
      },
      onHouseholdAnomaly: (anom) => {
        const reason =
          typeof anom.reason === "string"
            ? anom.reason
            : typeof anom.message === "string"
              ? anom.message
              : "Unusual household activity detected";
        setAnomalies((prev) =>
          [
            {
              id: `anom-${Date.now()}`,
              reason,
              event_id: typeof anom.event_id === "number" ? anom.event_id : undefined,
              created_at: new Date().toISOString(),
              raw: anom,
            },
            ...prev,
          ].slice(0, 20),
        );
      },
      onFamilyBoardUpdated: () => {
        setBoardRevision((n) => n + 1);
        setAmbientRefreshSignal((n) => n + 1);
      },
      onAgentRelayUpdate: () => {
        setRelayRevision((n) => n + 1);
      },
    });
    return () => {
      socket.disconnect();
    };
  }, [token]);

  // Optional 2-minute idle auto-kiosk timer
  useEffect(() => {
    if (!autoIdleEnabled || ambientOpen) return;
    let timer = window.setTimeout(() => setAmbientOpen(true), IDLE_TIMEOUT_MS);
    const reset = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => setAmbientOpen(true), IDLE_TIMEOUT_MS);
    };
    const eventsToWatch = ["pointerdown", "keydown", "touchstart", "mousemove"];
    for (const ev of eventsToWatch) {
      window.addEventListener(ev, reset, { passive: true });
    }
    return () => {
      window.clearTimeout(timer);
      for (const ev of eventsToWatch) {
        window.removeEventListener(ev, reset);
      }
    };
  }, [autoIdleEnabled, ambientOpen]);

  const handleApprovalCreated = useCallback((req: ApprovalRequest) => {
    setPendingApprovals((prev) =>
      prev.some((p) => p.id === req.id) ? prev : [req, ...prev],
    );
  }, []);

  const handleResolveApproval = useCallback(async (approvalId: number, approved: boolean) => {
    await resolveApproval(approvalId, approved);
    setPendingApprovals((prev) => prev.filter((p) => p.id !== approvalId));
  }, []);

  const handleDismissAnomaly = useCallback((id: string) => {
    setAnomalies((prev) => prev.filter((a) => a.id !== id));
  }, []);

  const handleDeviceUpdated = useCallback((updated: IoTDevice) => {
    setDevices((prev) => {
      const exists = prev.some((d) => d.device_key === updated.device_key);
      return exists
        ? prev.map((d) => (d.device_key === updated.device_key ? updated : d))
        : [...prev, updated];
    });
  }, []);

  const navItems: Array<{ id: NavTab; label: string; icon: typeof Radar }> = isKiosk
    ? [{ id: "radar", label: "Radar", icon: Radar }]
    : [
        { id: "radar", label: "Radar", icon: Radar },
        { id: "chat", label: "Chat", icon: MessageSquare },
        { id: "routines", label: "Routines", icon: Sparkles },
        { id: "family", label: "Family & Tasks", icon: Users },
        ...(isAdmin ? [{ id: "admin" as const, label: "Admin", icon: Shield }] : []),
      ];

  return (
    <div className="flex min-h-screen bg-[#090d16] text-slate-100">
      {/* Desktop / Tablet Sidebar */}
      <aside className="hidden w-56 shrink-0 flex-col border-r border-slate-800/90 bg-slate-950/95 p-3 md:flex">
        <div className="mb-6 flex items-center gap-2.5 px-2 pt-1">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-sky-500/30 bg-sky-500/10 text-sky-400">
            <Radar className="h-5 w-5" />
          </div>
          <div className="leading-tight">
            <div className="text-sm font-semibold text-slate-100">Jarvis OS</div>
            <div className="text-[10px] text-slate-400">Home Radar v4</div>
          </div>
        </div>

        <nav className="flex-1 space-y-1">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveTab(item.id)}
                className={`flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 text-xs font-medium transition ${
                  active
                    ? "bg-sky-500/15 text-sky-300 ring-1 ring-sky-500/30"
                    : "text-slate-400 hover:bg-slate-900 hover:text-slate-100"
                }`}
              >
                <Icon className="h-4 w-4" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="space-y-2 border-t border-slate-800/80 pt-3">
          <button
            type="button"
            onClick={() => setAutoIdleEnabled((v) => !v)}
            className={`flex w-full items-center justify-between rounded-xl px-3 py-2 text-[11px] transition ${
              autoIdleEnabled
                ? "bg-indigo-500/15 text-indigo-300"
                : "bg-slate-900 text-slate-400 hover:text-slate-200"
            }`}
          >
            <span className="inline-flex items-center gap-1.5">
              <Clock className="h-3.5 w-3.5" />
              Auto-Kiosk (2m)
            </span>
            <span className="font-semibold">{autoIdleEnabled ? "ON" : "OFF"}</span>
          </button>

          <button
            type="button"
            onClick={() => setAmbientOpen(true)}
            className="flex w-full items-center gap-2 rounded-xl border border-slate-800 bg-slate-900 px-3 py-2 text-[11px] text-slate-200 transition hover:border-sky-500/40 hover:text-sky-300"
          >
            <Moon className="h-3.5 w-3.5" />
            Ambient Kiosk Mode
          </button>
        </div>
      </aside>

      {/* Main content area */}
      <div className="flex min-w-0 flex-1 flex-col pb-16 md:pb-0">
        {/* Compact single-row top bar (< 12% viewport height) */}
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-2 border-b border-slate-800/90 bg-slate-950/90 px-4 backdrop-blur">
          <div className="flex items-center gap-2.5">
            <Radar className="h-5 w-5 text-sky-400 md:hidden" />
            <span className="text-sm font-semibold capitalize text-slate-100">
              {navItems.find((i) => i.id === activeTab)?.label || "Home Radar"}
            </span>
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium ${
                socketConnected
                  ? "bg-emerald-500/15 text-emerald-300"
                  : "bg-slate-800 text-slate-400"
              }`}
            >
              {socketConnected ? (
                <Wifi className="h-2.5 w-2.5" />
              ) : (
                <WifiOff className="h-2.5 w-2.5" />
              )}
              {socketConnected ? "Live" : "Syncing"}
            </span>
          </div>

          <div className="flex items-center gap-2">
            {pendingApprovals.length > 0 && !isKiosk && (
              <button
                type="button"
                onClick={() => setActiveTab("family")}
                className="inline-flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/15 px-2 py-1 text-[11px] font-medium text-amber-300"
              >
                <ShieldAlert className="h-3.5 w-3.5" />
                {pendingApprovals.length}
              </button>
            )}

            <button
              type="button"
              onClick={() => setAmbientOpen(true)}
              aria-label="Enter Ambient Kiosk Mode"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-300 transition hover:border-sky-500/40 hover:text-sky-300"
            >
              <Moon className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Ambient</span>
            </button>

            <div className="hidden items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1 text-xs text-slate-300 sm:flex">
              <span>{user.display_name || user.username}</span>
              <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-sky-300">
                {user.role}
              </span>
            </div>

            <button
              type="button"
              onClick={onLogout}
              aria-label="Sign out"
              className="rounded-lg border border-slate-800 bg-slate-900 p-1.5 text-slate-400 transition hover:bg-slate-800 hover:text-slate-100"
            >
              <LogOut className="h-4 w-4" />
            </button>
          </div>
        </header>

        <main className="flex flex-1 flex-col">
          {activeTab === "radar" && (
            <FloorplanWorkspace
              user={user}
              devices={devices}
              events={events}
              pendingApprovals={pendingApprovals}
              anomalies={anomalies}
              latestFloorplanPush={latestFloorplanPush}
              onDevicesChange={setDevices}
              onEventsChange={setEvents}
              onApprovalCreated={handleApprovalCreated}
              onResolveApproval={handleResolveApproval}
              onDismissAnomaly={handleDismissAnomaly}
            />
          )}

          {activeTab === "chat" && !isKiosk && (
            <ChatView
              pendingApprovals={pendingApprovals}
              onApprovalCreated={handleApprovalCreated}
              onResolveApproval={handleResolveApproval}
            />
          )}

          {activeTab === "routines" && !isKiosk && <RoutinesView />}

          {activeTab === "family" && !isKiosk && (
            <FamilyTasksView
              currentUser={user}
              boardRevision={boardRevision}
              relayRevision={relayRevision}
              pendingApprovals={pendingApprovals}
              householdEvents={events}
              onResolveApproval={handleResolveApproval}
            />
          )}

          {activeTab === "admin" && isAdmin && (
            <AdminView anomalies={anomalies} onDeviceUpdated={handleDeviceUpdated} />
          )}
        </main>
      </div>

      {/* Mobile bottom navigation bar */}
      <nav className="fixed bottom-0 left-0 right-0 z-30 flex items-center justify-around border-t border-slate-800 bg-slate-950/95 py-1.5 backdrop-blur md:hidden">
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setActiveTab(item.id)}
              className={`flex flex-col items-center gap-0.5 rounded-lg px-3 py-1 text-[10px] font-medium transition ${
                active ? "text-sky-400" : "text-slate-400"
              }`}
            >
              <Icon className="h-4 w-4" />
              <span>{item.label.split(" ")[0]}</span>
            </button>
          );
        })}
      </nav>

      {ambientOpen && (
        <AmbientKioskOverlay
          refreshSignal={ambientRefreshSignal}
          onWake={() => setAmbientOpen(false)}
        />
      )}
    </div>
  );
}

export default function App() {
  const [token, setToken] = useState<string | null>(() => getStoredToken());
  const [user, setUser] = useState<UserProfile | null>(null);
  const [booting, setBooting] = useState<boolean>(() => Boolean(getStoredToken()));

  useEffect(() => {
    if (!token) {
      setBooting(false);
      return;
    }
    let cancelled = false;
    fetchMe()
      .then((res) => {
        if (!cancelled) {
          setUser(res.user);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setStoredToken(null);
          setToken(null);
          setUser(null);
        }
      })
      .finally(() => {
        if (!cancelled) setBooting(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  if (booting) {
    return (
      <div className="radar-grid flex min-h-screen items-center justify-center bg-[#090d16] text-sm text-sky-300">
        Connecting to Jarvis Home Radar...
      </div>
    );
  }

  if (!token || !user) {
    return (
      <AuthScreen
        onAuthenticated={(newToken, profile) => {
          setToken(newToken);
          setUser(profile);
        }}
      />
    );
  }

  return (
    <UnifiedDashboard
      token={token}
      user={user}
      onLogout={() => {
        setStoredToken(null);
        setToken(null);
        setUser(null);
      }}
    />
  );
}
