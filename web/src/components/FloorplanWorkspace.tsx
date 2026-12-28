import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import {
  Activity,
  BellRing,
  Eye,
  Lightbulb,
  Lock,
  LogOut,
  MapPin,
  PencilRuler,
  Plus,
  Radar,
  Radio,
  Save,
  ShieldAlert,
  Thermometer,
  ToggleLeft,
  Trash2,
  Tv,
  Upload,
  Wifi,
  WifiOff,
  Zap,
} from "lucide-react";
import {
  controlDevice,
  extractFloorplanFromImage,
  fetchActiveFloorplan,
  fetchDashboardOverview,
  resolveApproval,
  saveActiveFloorplan,
  updateDeviceMetadata,
} from "../lib/api";
import { connectRadarSocket } from "../lib/socket";
import type {
  ApprovalRequest,
  AutonomyMode,
  DevicePin,
  FloorplanLayout,
  FloorplanRoom,
  HouseholdEvent,
  IoTDevice,
  UserProfile,
} from "../types";
import { isDeviceActive, RoomInspectorDrawer } from "./RoomInspectorDrawer";

interface FloorplanWorkspaceProps {
  token: string;
  user: UserProfile;
  onLogout: () => void;
}

const ROOM_COLOR_SWATCHES = [
  "#38bdf8",
  "#34d399",
  "#a78bfa",
  "#fbbf24",
  "#f472b6",
  "#60a5fa",
  "#2dd4bf",
  "#fb7185",
];

const DEFAULT_LAYOUT: FloorplanLayout = {
  canvas: { width: 1200, height: 800, grid_size: 20 },
  rooms: [],
  device_pins: [],
};

function snap(value: number, gridSize: number): number {
  return Math.round(value / gridSize) * gridSize;
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

function findRoomContainingPoint(
  rooms: FloorplanRoom[],
  x: number,
  y: number,
): FloorplanRoom | null {
  for (let i = rooms.length - 1; i >= 0; i--) {
    const r = rooms[i];
    if (x >= r.x && x <= r.x + r.width && y >= r.y && y <= r.y + r.height) {
      return r;
    }
  }
  return null;
}

function deviceGlowColor(device: IoTDevice, active: boolean): string {
  if (!active) return "#64748b";
  switch (device.category) {
    case "light":
    case "switch":
      return "#fbbf24";
    case "tv":
      return "#818cf8";
    case "lock":
      return "#fb7185";
    case "presence_sensor":
      return "#34d399";
    case "climate":
      return "#38bdf8";
    default:
      return "#38bdf8";
  }
}

function categoryIconComponent(category: IoTDevice["category"]) {
  switch (category) {
    case "light":
      return Lightbulb;
    case "tv":
      return Tv;
    case "lock":
      return Lock;
    case "presence_sensor":
      return Radio;
    case "climate":
      return Thermometer;
    default:
      return ToggleLeft;
  }
}

type DragState =
  | {
      kind: "move-room";
      roomId: string;
      startX: number;
      startY: number;
      origX: number;
      origY: number;
    }
  | {
      kind: "resize-room";
      roomId: string;
      startX: number;
      startY: number;
      origW: number;
      origH: number;
    }
  | {
      kind: "move-pin";
      deviceKey: string;
      startX: number;
      startY: number;
      origX: number;
      origY: number;
    };

export function FloorplanWorkspace({ token, user, onLogout }: FloorplanWorkspaceProps) {
  const [mode, setMode] = useState<"radar" | "editor">("radar");
  const [floorplanName, setFloorplanName] = useState("Home Floorplan");
  const [savedLayout, setSavedLayout] = useState<FloorplanLayout>(DEFAULT_LAYOUT);
  const [draftLayout, setDraftLayout] = useState<FloorplanLayout>(DEFAULT_LAYOUT);
  const [devices, setDevices] = useState<IoTDevice[]>([]);
  const [events, setEvents] = useState<HouseholdEvent[]>([]);
  const [pendingApprovals, setPendingApprovals] = useState<ApprovalRequest[]>([]);
  const [socketConnected, setSocketConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
  const [toast, setToast] = useState<{ kind: "info" | "warn" | "error"; text: string } | null>(
    null,
  );

  const [inspectedRoomId, setInspectedRoomId] = useState<string | null>(null);
  const [selectedRoomId, setSelectedRoomId] = useState<string | null>(null);
  const [dragState, setDragState] = useState<DragState | null>(null);

  const svgRef = useRef<SVGSVGElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const canEdit = user.role === "admin" || user.role === "member";

  const showToast = useCallback((kind: "info" | "warn" | "error", text: string) => {
    setToast({ kind, text });
    window.setTimeout(() => {
      setToast((curr) => (curr?.text === text ? null : curr));
    }, 5000);
  }, []);

  const activeLayout = mode === "editor" ? draftLayout : savedLayout;
  const gridSize = activeLayout.canvas.grid_size || 20;
  const canvasW = activeLayout.canvas.width || 1200;
  const canvasH = activeLayout.canvas.height || 800;

  const hydrate = useCallback(async () => {
    try {
      const [fpData, overview] = await Promise.all([
        fetchActiveFloorplan(),
        fetchDashboardOverview().catch(() => null),
      ]);
      setFloorplanName(fpData.floorplan.name || "Home Floorplan");
      setSavedLayout(fpData.floorplan.layout_json || DEFAULT_LAYOUT);
      setDraftLayout(fpData.floorplan.layout_json || DEFAULT_LAYOUT);
      setDevices(fpData.devices || []);
      setEvents(fpData.household_events || []);
      if (overview?.pending_approvals) {
        setPendingApprovals(overview.pending_approvals);
      }
      setHasUnsavedChanges(false);
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Failed to load floorplan state");
    } finally {
      setLoading(false);
    }
  }, [showToast]);

  useEffect(() => {
    hydrate();
  }, [hydrate]);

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
      },
      onHouseholdEvent: (ev) => {
        setEvents((prev) => [ev, ...prev].slice(0, 30));
      },
      onFloorplanUpdated: (fp) => {
        setFloorplanName(fp.name || "Home Floorplan");
        setSavedLayout(fp.layout_json || DEFAULT_LAYOUT);
        if (!hasUnsavedChanges) {
          setDraftLayout(fp.layout_json || DEFAULT_LAYOUT);
        }
        showToast("info", "Floorplan updated live from another session.");
      },
      onApprovalRequired: (req) => {
        setPendingApprovals((prev) => {
          if (prev.some((p) => p.id === req.id)) return prev;
          return [req, ...prev];
        });
        showToast("warn", `Red-Light approval required: ${req.action}`);
      },
      onHouseholdAnomaly: (anom) => {
        const msg =
          typeof anom.reason === "string"
            ? anom.reason
            : typeof anom.message === "string"
              ? anom.message
              : "Unusual household activity detected";
        showToast("warn", `Anomaly alert: ${msg}`);
        setEvents((prev) =>
          [
            {
              source_app: "Jarvis Anomaly Guard",
              package_name: "jarvis.anomaly",
              title: "Household Anomaly",
              body: msg,
              event_type: "anomaly",
              created_at: new Date().toISOString(),
            },
            ...prev,
          ].slice(0, 30),
        );
      },
    });
    return () => {
      socket.disconnect();
    };
  }, [token, hasUnsavedChanges, showToast]);

  const deviceByKey = useMemo(() => {
    const map = new Map<string, IoTDevice>();
    for (const dev of devices) {
      map.set(dev.device_key, dev);
    }
    return map;
  }, [devices]);

  const inspectedRoom = useMemo(
    () => savedLayout.rooms.find((r) => r.id === inspectedRoomId) || null,
    [savedLayout.rooms, inspectedRoomId],
  );

  const inspectedRoomDevices = useMemo(() => {
    if (!inspectedRoom) return [];
    const pinnedKeys = new Set(
      savedLayout.device_pins
        .filter((p) => p.room_id === inspectedRoom.id)
        .map((p) => p.device_key),
    );
    return devices.filter(
      (d) =>
        pinnedKeys.has(d.device_key) ||
        (d.room && d.room.trim().toLowerCase() === inspectedRoom.name.trim().toLowerCase()),
    );
  }, [inspectedRoom, savedLayout.device_pins, devices]);

  const selectedRoom = useMemo(
    () => draftLayout.rooms.find((r) => r.id === selectedRoomId) || null,
    [draftLayout.rooms, selectedRoomId],
  );

  function toSvgPoint(clientX: number, clientY: number): { x: number; y: number } {
    const svg = svgRef.current;
    if (!svg) return { x: 0, y: 0 };
    const pt = svg.createSVGPoint();
    pt.x = clientX;
    pt.y = clientY;
    const ctm = svg.getScreenCTM();
    if (!ctm) return { x: 0, y: 0 };
    const transformed = pt.matrixTransform(ctm.inverse());
    return { x: transformed.x, y: transformed.y };
  }

  function mutateDraft(updater: (prev: FloorplanLayout) => FloorplanLayout) {
    setDraftLayout((prev) => updater(prev));
    setHasUnsavedChanges(true);
  }

  function handleAddRoom() {
    const idx = draftLayout.rooms.length + 1;
    const offset = ((idx - 1) % 6) * 40;
    const newRoom: FloorplanRoom = {
      id: `room_${Date.now()}_${idx}`,
      name: `Room ${idx}`,
      purpose: "Custom zone",
      x: snap(80 + offset, gridSize),
      y: snap(80 + offset, gridSize),
      width: 260,
      height: 180,
      color: ROOM_COLOR_SWATCHES[(idx - 1) % ROOM_COLOR_SWATCHES.length],
    };
    mutateDraft((prev) => ({
      ...prev,
      rooms: [...prev.rooms, newRoom],
    }));
    setSelectedRoomId(newRoom.id);
    setMode("editor");
  }

  function handleDeleteRoom(roomId: string) {
    mutateDraft((prev) => ({
      ...prev,
      rooms: prev.rooms.filter((r) => r.id !== roomId),
      device_pins: prev.device_pins.map((p) =>
        p.room_id === roomId ? { ...p, room_id: null } : p,
      ),
    }));
    if (selectedRoomId === roomId) {
      setSelectedRoomId(null);
    }
  }

  function handlePointerMove(e: ReactPointerEvent<SVGSVGElement>) {
    if (!dragState || mode !== "editor") return;
    const pt = toSvgPoint(e.clientX, e.clientY);
    const dx = pt.x - dragState.startX;
    const dy = pt.y - dragState.startY;

    if (dragState.kind === "move-room") {
      mutateDraft((prev) => ({
        ...prev,
        rooms: prev.rooms.map((r) => {
          if (r.id !== dragState.roomId) return r;
          const nextX = clamp(snap(dragState.origX + dx, gridSize), 0, canvasW - r.width);
          const nextY = clamp(snap(dragState.origY + dy, gridSize), 0, canvasH - r.height);
          return { ...r, x: nextX, y: nextY };
        }),
      }));
    } else if (dragState.kind === "resize-room") {
      mutateDraft((prev) => ({
        ...prev,
        rooms: prev.rooms.map((r) => {
          if (r.id !== dragState.roomId) return r;
          const nextW = clamp(snap(dragState.origW + dx, gridSize), 80, canvasW - r.x);
          const nextH = clamp(snap(dragState.origH + dy, gridSize), 80, canvasH - r.y);
          return { ...r, width: nextW, height: nextH };
        }),
      }));
    } else if (dragState.kind === "move-pin") {
      mutateDraft((prev) => {
        const nextX = clamp(snap(dragState.origX + dx, gridSize), 20, canvasW - 20);
        const nextY = clamp(snap(dragState.origY + dy, gridSize), 20, canvasH - 20);
        const containerRoom = findRoomContainingPoint(prev.rooms, nextX, nextY);
        return {
          ...prev,
          device_pins: prev.device_pins.map((p) =>
            p.device_key === dragState.deviceKey
              ? { ...p, x: nextX, y: nextY, room_id: containerRoom ? containerRoom.id : null }
              : p,
          ),
        };
      });
    }
  }

  function handlePointerUp() {
    setDragState(null);
  }

  function handleDeviceDragStart(e: DragEvent<HTMLDivElement>, deviceKey: string) {
    e.dataTransfer.setData("text/jarvis-device-key", deviceKey);
    e.dataTransfer.effectAllowed = "copyMove";
  }

  function handleCanvasDrop(e: DragEvent<HTMLDivElement>) {
    if (mode !== "editor") return;
    e.preventDefault();
    const deviceKey = e.dataTransfer.getData("text/jarvis-device-key");
    if (!deviceKey) return;
    const pt = toSvgPoint(e.clientX, e.clientY);
    const x = clamp(snap(pt.x, gridSize), 20, canvasW - 20);
    const y = clamp(snap(pt.y, gridSize), 20, canvasH - 20);
    const room = findRoomContainingPoint(draftLayout.rooms, x, y);
    placeOrMovePin(deviceKey, x, y, room ? room.id : null);
  }

  function placeOrMovePin(deviceKey: string, x: number, y: number, roomId: string | null) {
    mutateDraft((prev) => {
      const existing = prev.device_pins.some((p) => p.device_key === deviceKey);
      const nextPin: DevicePin = { device_key: deviceKey, room_id: roomId, x, y };
      return {
        ...prev,
        device_pins: existing
          ? prev.device_pins.map((p) => (p.device_key === deviceKey ? nextPin : p))
          : [...prev.device_pins, nextPin],
      };
    });
  }

  function removePin(deviceKey: string) {
    mutateDraft((prev) => ({
      ...prev,
      device_pins: prev.device_pins.filter((p) => p.device_key !== deviceKey),
    }));
  }

  async function handleSaveLayout() {
    setSaving(true);
    try {
      const res = await saveActiveFloorplan(floorplanName, draftLayout);
      setSavedLayout(res.floorplan.layout_json);
      setDraftLayout(res.floorplan.layout_json);
      setDevices(res.devices);
      setHasUnsavedChanges(false);
      showToast("info", "2D floorplan saved and synced across household screens.");
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Failed to save floorplan");
    } finally {
      setSaving(false);
    }
  }

  async function handleImageSelected(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setExtracting(true);
    try {
      const res = await extractFloorplanFromImage(file);
      setDraftLayout(res.layout_json);
      setMode("editor");
      setHasUnsavedChanges(true);
      if (res.layout_json.rooms.length > 0) {
        setSelectedRoomId(res.layout_json.rooms[0].id);
      }
      showToast(
        res.used_fallback ? "warn" : "info",
        res.used_fallback
          ? `Loaded proportional draft (${res.layout_json.rooms.length} zones) via offline fallback. Adjust & save!`
          : `Extracted ${res.layout_json.rooms.length} rooms via Vision AI. Fine-tune & save!`,
      );
    } catch (err) {
      showToast(
        "error",
        err instanceof Error ? err.message : "Failed to extract layout from image",
      );
    } finally {
      setExtracting(false);
    }
  }

  async function handleToggleDevice(device: IoTDevice, overrideObserveOnly = false) {
    const active = isDeviceActive(device);
    const nextState =
      device.category === "lock"
        ? { locked: active }
        : { power: active ? "off" : "on" };

    const res = await controlDevice(device.device_key, nextState, overrideObserveOnly);
    if (res.requires_approval && res.approval_request) {
      setPendingApprovals((prev) =>
        prev.some((p) => p.id === res.approval_request!.id)
          ? prev
          : [res.approval_request!, ...prev],
      );
      showToast("warn", "Red-Light approval request created for smart lock action.");
      return;
    }
    if (res.device) {
      setDevices((prev) =>
        prev.map((d) => (d.device_key === res.device!.device_key ? res.device! : d)),
      );
    }
  }

  async function handleToggleAutonomy(device: IoTDevice) {
    const nextMode: AutonomyMode =
      device.autonomy_mode === "observe_only" ? "autonomous" : "observe_only";
    try {
      const res = await updateDeviceMetadata(device.device_key, { autonomy_mode: nextMode });
      setDevices((prev) =>
        prev.map((d) => (d.device_key === res.device.device_key ? res.device : d)),
      );
      showToast("info", `${device.name} switched to ${nextMode}.`);
    } catch (err) {
      showToast(
        "error",
        err instanceof Error ? err.message : "Could not update device autonomy mode",
      );
    }
  }

  async function handleResolveApproval(approvalId: number, approved: boolean) {
    try {
      await resolveApproval(approvalId, approved);
      setPendingApprovals((prev) => prev.filter((p) => p.id !== approvalId));
      showToast("info", approved ? "Action approved." : "Action rejected.");
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Approval resolution failed");
    }
  }

  return (
    <div className="flex min-h-screen flex-col bg-[#090d16] text-slate-100">
      <input
        ref={fileInputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        className="hidden"
        onChange={handleImageSelected}
      />

      {/* Compact single-row header (< 12% viewport height) */}
      <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-3 border-b border-slate-800/90 bg-slate-950/90 px-4 backdrop-blur">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-sky-500/30 bg-sky-500/10 text-sky-400">
            <Radar className="h-4 w-4" />
          </div>
          <div className="leading-tight">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <span>{floorplanName}</span>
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
          </div>
        </div>

        <nav className="flex items-center gap-1 rounded-xl border border-slate-800 bg-slate-900/90 p-1">
          <button
            type="button"
            onClick={() => setMode("radar")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
              mode === "radar"
                ? "bg-sky-500/20 text-sky-300"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Activity className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Live Home Radar</span>
            <span className="sm:hidden">Radar</span>
          </button>
          {canEdit && (
            <button
              type="button"
              onClick={() => setMode("editor")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                mode === "editor"
                  ? "bg-sky-500/20 text-sky-300"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <PencilRuler className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">2D Studio Editor</span>
              <span className="sm:hidden">Editor</span>
            </button>
          )}
        </nav>

        <div className="flex items-center gap-2">
          {canEdit && mode === "editor" && (
            <>
              <button
                type="button"
                disabled={extracting}
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-300 disabled:opacity-60"
              >
                <Upload className="h-3.5 w-3.5" />
                <span className="hidden md:inline">
                  {extracting ? "Extracting..." : "Photo/Sketch to 2D"}
                </span>
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={handleSaveLayout}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  hasUnsavedChanges
                    ? "bg-sky-500 text-slate-950 hover:bg-sky-400"
                    : "border border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700"
                } disabled:opacity-60`}
              >
                <Save className="h-3.5 w-3.5" />
                <span>{saving ? "Saving..." : "Save"}</span>
              </button>
            </>
          )}

          {pendingApprovals.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/15 px-2 py-1 text-[11px] font-medium text-amber-300">
              <ShieldAlert className="h-3.5 w-3.5" />
              {pendingApprovals.length}
            </span>
          )}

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

      {toast && (
        <div
          className={`fixed bottom-4 right-4 z-50 max-w-sm rounded-xl border px-4 py-2.5 text-xs shadow-xl backdrop-blur ${
            toast.kind === "error"
              ? "border-rose-500/40 bg-rose-950/90 text-rose-200"
              : toast.kind === "warn"
                ? "border-amber-500/40 bg-amber-950/90 text-amber-200"
                : "border-sky-500/40 bg-slate-900/95 text-sky-200"
          }`}
        >
          {toast.text}
        </div>
      )}

      <main className="flex flex-1 flex-col gap-3 p-3 lg:flex-row">
        {/* Floorplan SVG Stage */}
        <section
          className="relative flex flex-1 flex-col overflow-hidden rounded-2xl border border-slate-800/90 bg-slate-950/80 shadow-inner"
          onDragOver={(e) => {
            if (mode === "editor") e.preventDefault();
          }}
          onDrop={handleCanvasDrop}
        >
          {loading ? (
            <div className="flex flex-1 items-center justify-center py-24 text-sm text-slate-400">
              Loading floorplan telemetry...
            </div>
          ) : (
            <div className="radar-grid relative flex flex-1 items-center justify-center p-2 sm:p-4">
              {activeLayout.rooms.length === 0 && (
                <div className="pointer-events-auto absolute inset-0 z-10 flex items-center justify-center bg-[#090d16]/75 p-6 backdrop-blur-[2px]">
                  <div className="max-w-md rounded-2xl border border-slate-800 bg-slate-900/95 p-6 text-center shadow-2xl">
                    <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl border border-sky-500/30 bg-sky-500/10 text-sky-400">
                      <PencilRuler className="h-6 w-6" />
                    </div>
                    <h2 className="text-base font-semibold text-slate-100">
                      Your 2D Floorplan Canvas Is Empty
                    </h2>
                    <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                      Jarvis ships with zero hardcoded house templates. Draw your rooms on the
                      snap-to-grid canvas or upload a photo/sketch to bootstrap zones automatically.
                    </p>
                    {canEdit && (
                      <div className="mt-5 flex flex-wrap justify-center gap-2.5">
                        <button
                          type="button"
                          onClick={() => {
                            setMode("editor");
                            handleAddRoom();
                          }}
                          className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950 transition hover:bg-sky-400"
                        >
                          <Plus className="h-4 w-4" />
                          Open 2D Studio Editor
                        </button>
                        <button
                          type="button"
                          onClick={() => fileInputRef.current?.click()}
                          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-300"
                        >
                          <Upload className="h-4 w-4" />
                          Extract 2D Map from Sketch/Photo
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              )}

              <svg
                ref={svgRef}
                viewBox={`0 0 ${canvasW} ${canvasH}`}
                className="h-auto max-h-[76vh] w-full select-none rounded-xl border border-slate-800/80 bg-[#070b14]"
                onPointerMove={handlePointerMove}
                onPointerUp={handlePointerUp}
                onPointerLeave={handlePointerUp}
              >
                <defs>
                  <pattern
                    id="editor-grid"
                    width={gridSize}
                    height={gridSize}
                    patternUnits="userSpaceOnUse"
                  >
                    <path
                      d={`M ${gridSize} 0 L 0 0 0 ${gridSize}`}
                      fill="none"
                      stroke="rgba(56,189,248,0.08)"
                      strokeWidth="1"
                    />
                  </pattern>
                  <filter id="glow-amber" x="-80%" y="-80%" width="260%" height="260%">
                    <feGaussianBlur stdDeviation="6" result="blur" />
                    <feMerge>
                      <feMergeNode in="blur" />
                      <feMergeNode in="SourceGraphic" />
                    </feMerge>
                  </filter>
                </defs>

                <rect width={canvasW} height={canvasH} fill="url(#editor-grid)" />

                {/* Rooms */}
                {activeLayout.rooms.map((room) => {
                  const isSelected = mode === "editor" && selectedRoomId === room.id;
                  const activeCount = devices.filter((d) => {
                    const pinned = activeLayout.device_pins.some(
                      (p) => p.room_id === room.id && p.device_key === d.device_key,
                    );
                    const named =
                      d.room && d.room.trim().toLowerCase() === room.name.trim().toLowerCase();
                    return (pinned || named) && isDeviceActive(d);
                  }).length;

                  return (
                    <g
                      key={room.id}
                      className={mode === "editor" ? "cursor-move" : "cursor-pointer"}
                      onClick={() => {
                        if (mode === "radar") {
                          setInspectedRoomId(room.id);
                        } else {
                          setSelectedRoomId(room.id);
                        }
                      }}
                      onPointerDown={(e) => {
                        if (mode !== "editor") return;
                        e.stopPropagation();
                        setSelectedRoomId(room.id);
                        const pt = toSvgPoint(e.clientX, e.clientY);
                        setDragState({
                          kind: "move-room",
                          roomId: room.id,
                          startX: pt.x,
                          startY: pt.y,
                          origX: room.x,
                          origY: room.y,
                        });
                      }}
                    >
                      <rect
                        x={room.x}
                        y={room.y}
                        width={room.width}
                        height={room.height}
                        rx={14}
                        fill={room.color}
                        fillOpacity={activeCount > 0 && mode === "radar" ? 0.2 : 0.1}
                        stroke={isSelected ? "#f8fafc" : room.color}
                        strokeWidth={isSelected ? 3 : activeCount > 0 ? 2.5 : 1.5}
                        strokeOpacity={isSelected ? 0.95 : 0.75}
                      />
                      <text
                        x={room.x + 16}
                        y={room.y + 30}
                        fill="#f1f5f9"
                        fontSize="16"
                        fontWeight="600"
                        className="pointer-events-none"
                      >
                        {room.name}
                      </text>
                      {room.purpose && (
                        <text
                          x={room.x + 16}
                          y={room.y + 50}
                          fill="#94a3b8"
                          fontSize="12"
                          className="pointer-events-none"
                        >
                          {room.purpose.slice(0, 38)}
                        </text>
                      )}
                      {mode === "radar" && activeCount > 0 && (
                        <g className="pointer-events-none">
                          <rect
                            x={room.x + room.width - 78}
                            y={room.y + 14}
                            width={64}
                            height={22}
                            rx={11}
                            fill="rgba(14,165,233,0.22)"
                            stroke="rgba(56,189,248,0.6)"
                            strokeWidth="1"
                          />
                          <text
                            x={room.x + room.width - 46}
                            y={room.y + 29}
                            fill="#bae6fd"
                            fontSize="11"
                            fontWeight="600"
                            textAnchor="middle"
                          >
                            {activeCount} ON
                          </text>
                        </g>
                      )}

                      {mode === "editor" && isSelected && (
                        <rect
                          x={room.x + room.width - 16}
                          y={room.y + room.height - 16}
                          width={16}
                          height={16}
                          rx={4}
                          fill="#f8fafc"
                          stroke="#0f172a"
                          strokeWidth="2"
                          className="cursor-nwse-resize"
                          onPointerDown={(e) => {
                            e.stopPropagation();
                            const pt = toSvgPoint(e.clientX, e.clientY);
                            setDragState({
                              kind: "resize-room",
                              roomId: room.id,
                              startX: pt.x,
                              startY: pt.y,
                              origW: room.width,
                              origH: room.height,
                            });
                          }}
                        />
                      )}
                    </g>
                  );
                })}

                {/* Device Pins */}
                {activeLayout.device_pins.map((pin) => {
                  const dev = deviceByKey.get(pin.device_key);
                  const active = dev ? isDeviceActive(dev) : false;
                  const glow = dev ? deviceGlowColor(dev, active) : "#64748b";
                  const Icon = dev ? categoryIconComponent(dev.category) : MapPin;

                  return (
                    <g
                      key={pin.device_key}
                      transform={`translate(${pin.x}, ${pin.y})`}
                      className={mode === "editor" ? "cursor-grab" : "cursor-pointer"}
                      onClick={(e) => {
                        if (mode !== "radar") return;
                        e.stopPropagation();
                        const room =
                          savedLayout.rooms.find((r) => r.id === pin.room_id) ||
                          findRoomContainingPoint(savedLayout.rooms, pin.x, pin.y);
                        if (room) setInspectedRoomId(room.id);
                      }}
                      onPointerDown={(e) => {
                        if (mode !== "editor") return;
                        e.stopPropagation();
                        const pt = toSvgPoint(e.clientX, e.clientY);
                        setDragState({
                          kind: "move-pin",
                          deviceKey: pin.device_key,
                          startX: pt.x,
                          startY: pt.y,
                          origX: pin.x,
                          origY: pin.y,
                        });
                      }}
                    >
                      {active && (
                        <circle
                          r={24}
                          fill={glow}
                          fillOpacity={0.22}
                          filter="url(#glow-amber)"
                        />
                      )}
                      <circle
                        r={16}
                        fill="#0f172a"
                        stroke={glow}
                        strokeWidth={active ? 2.8 : 1.6}
                      />
                      <foreignObject x={-9} y={-9} width={18} height={18} className="pointer-events-none">
                        <div className="flex h-full w-full items-center justify-center">
                          <Icon
                            style={{ color: glow }}
                            className="h-3.5 w-3.5"
                          />
                        </div>
                      </foreignObject>
                      <text
                        y={30}
                        fill="#cbd5e1"
                        fontSize="11"
                        fontWeight="500"
                        textAnchor="middle"
                        className="pointer-events-none"
                      >
                        {(dev?.name || pin.device_key).slice(0, 18)}
                      </text>
                    </g>
                  );
                })}
              </svg>
            </div>
          )}

          {/* Compact live event ticker at bottom of stage */}
          <footer className="flex items-center gap-3 overflow-x-auto border-t border-slate-800/80 bg-slate-950/95 px-4 py-2 text-xs">
            <span className="inline-flex shrink-0 items-center gap-1.5 font-semibold text-sky-400">
              <BellRing className="h-3.5 w-3.5" />
              Live Feed
            </span>
            {events.length === 0 ? (
              <span className="text-slate-500">
                Waiting for household_events (door locks, sensors, device transitions)...
              </span>
            ) : (
              events.slice(0, 6).map((ev, idx) => (
                <span
                  key={ev.id ?? `${ev.event_type}-${idx}`}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-slate-800 bg-slate-900 px-2.5 py-0.5 text-[11px] text-slate-300"
                >
                  <Zap className="h-3 w-3 text-amber-400" />
                  <strong className="font-medium text-slate-100">{ev.title}</strong>
                  {ev.body && <span className="text-slate-400">{ev.body.slice(0, 36)}</span>}
                </span>
              ))
            )}
          </footer>
        </section>

        {/* Right Sidebar: Editor Controls or Radar Overview */}
        {mode === "editor" && canEdit ? (
          <aside className="flex w-full flex-col gap-3 lg:w-80">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-4">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-slate-100">Floorplan Controls</h2>
                <button
                  type="button"
                  onClick={handleAddRoom}
                  className="inline-flex items-center gap-1 rounded-lg bg-sky-500/20 px-2.5 py-1 text-xs font-medium text-sky-300 hover:bg-sky-500/30"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Add Room
                </button>
              </div>
              <label htmlFor="fp-name" className="mb-1 block text-[11px] text-slate-400">
                Plan Name
              </label>
              <input
                id="fp-name"
                type="text"
                value={floorplanName}
                onChange={(e) => {
                  setFloorplanName(e.target.value);
                  setHasUnsavedChanges(true);
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100 outline-none focus:border-sky-500"
              />
            </div>

            {selectedRoom && (
              <div className="space-y-3 rounded-2xl border border-sky-500/30 bg-slate-900/80 p-4">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-sky-300">
                    Selected Room
                  </h3>
                  <button
                    type="button"
                    onClick={() => handleDeleteRoom(selectedRoom.id)}
                    aria-label="Delete room"
                    className="rounded-lg p-1 text-rose-400 hover:bg-rose-500/15"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>

                <div>
                  <label className="mb-1 block text-[11px] text-slate-400">Name</label>
                  <input
                    type="text"
                    value={selectedRoom.name}
                    onChange={(e) => {
                      const val = e.target.value;
                      mutateDraft((prev) => ({
                        ...prev,
                        rooms: prev.rooms.map((r) =>
                          r.id === selectedRoom.id ? { ...r, name: val } : r,
                        ),
                      }));
                    }}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 outline-none focus:border-sky-500"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-[11px] text-slate-400">
                    Functional Purpose
                  </label>
                  <input
                    type="text"
                    value={selectedRoom.purpose}
                    onChange={(e) => {
                      const val = e.target.value;
                      mutateDraft((prev) => ({
                        ...prev,
                        rooms: prev.rooms.map((r) =>
                          r.id === selectedRoom.id ? { ...r, purpose: val } : r,
                        ),
                      }));
                    }}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 outline-none focus:border-sky-500"
                  />
                </div>

                <div>
                  <span className="mb-1.5 block text-[11px] text-slate-400">Color</span>
                  <div className="flex flex-wrap gap-1.5">
                    {ROOM_COLOR_SWATCHES.map((swatch) => (
                      <button
                        key={swatch}
                        type="button"
                        aria-label={`Set room color ${swatch}`}
                        onClick={() =>
                          mutateDraft((prev) => ({
                            ...prev,
                            rooms: prev.rooms.map((r) =>
                              r.id === selectedRoom.id ? { ...r, color: swatch } : r,
                            ),
                          }))
                        }
                        className={`h-6 w-6 rounded-full border-2 transition ${
                          selectedRoom.color === swatch ? "border-white scale-110" : "border-transparent"
                        }`}
                        style={{ backgroundColor: swatch }}
                      />
                    ))}
                  </div>
                </div>
              </div>
            )}

            <div className="flex-1 overflow-y-auto rounded-2xl border border-slate-800 bg-slate-900/75 p-4">
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
                IoT Devices (Drag onto canvas)
              </h3>
              {devices.length === 0 ? (
                <p className="text-xs text-slate-500">
                  No IoT devices registered yet. Add them via `/api/iot/devices`.
                </p>
              ) : (
                <div className="space-y-2">
                  {devices.map((dev) => {
                    const pinned = draftLayout.device_pins.some(
                      (p) => p.device_key === dev.device_key,
                    );
                    const observeOnly = dev.autonomy_mode === "observe_only";
                    return (
                      <div
                        key={dev.device_key}
                        draggable
                        onDragStart={(e) => handleDeviceDragStart(e, dev.device_key)}
                        className="rounded-xl border border-slate-800 bg-slate-950/90 p-2.5 text-xs transition hover:border-sky-500/40"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-slate-200 truncate">{dev.name}</span>
                          {pinned ? (
                            <button
                              type="button"
                              onClick={() => removePin(dev.device_key)}
                              className="text-[10px] text-rose-400 hover:underline"
                            >
                              Unpin
                            </button>
                          ) : (
                            <button
                              type="button"
                              onClick={() => {
                                const targetRoom = selectedRoom || draftLayout.rooms[0] || null;
                                const px = targetRoom
                                  ? snap(targetRoom.x + targetRoom.width / 2, gridSize)
                                  : snap(canvasW / 2, gridSize);
                                const py = targetRoom
                                  ? snap(targetRoom.y + targetRoom.height / 2, gridSize)
                                  : snap(canvasH / 2, gridSize);
                                placeOrMovePin(dev.device_key, px, py, targetRoom?.id ?? null);
                              }}
                              className="text-[10px] text-sky-400 hover:underline"
                            >
                              Pin
                            </button>
                          )}
                        </div>
                        <div className="mt-1.5 flex items-center justify-between gap-2">
                          <span className="text-[10px] text-slate-500">{dev.category}</span>
                          <button
                            type="button"
                            onClick={() => handleToggleAutonomy(dev)}
                            className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium transition ${
                              observeOnly
                                ? "bg-amber-500/15 text-amber-300 hover:bg-amber-500/25"
                                : "bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25"
                            }`}
                          >
                            {observeOnly && <Eye className="h-2.5 w-2.5" />}
                            {dev.autonomy_mode}
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </aside>
        ) : null}
      </main>

      <RoomInspectorDrawer
        room={inspectedRoom}
        devices={inspectedRoomDevices}
        pendingApprovals={pendingApprovals}
        canControl={canEdit}
        onClose={() => setInspectedRoomId(null)}
        onToggleDevice={handleToggleDevice}
        onResolveApproval={handleResolveApproval}
      />
    </div>
  );
}
