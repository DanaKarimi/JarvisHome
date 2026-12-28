import { useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  Eye,
  Lightbulb,
  Lock,
  Power,
  Radio,
  ShieldAlert,
  Thermometer,
  ToggleLeft,
  Tv,
  WifiOff,
  X,
  XCircle,
} from "lucide-react";
import type { ApprovalRequest, FloorplanRoom, IoTDevice } from "../types";

interface RoomInspectorDrawerProps {
  room: FloorplanRoom | null;
  devices: IoTDevice[];
  pendingApprovals: ApprovalRequest[];
  canControl: boolean;
  onClose: () => void;
  onToggleDevice: (device: IoTDevice, overrideObserveOnly?: boolean) => Promise<void>;
  onResolveApproval: (approvalId: number, approved: boolean) => Promise<void>;
}

export function isDeviceActive(device: IoTDevice): boolean {
  const st = device.state_json || {};
  if (typeof st.power === "string") {
    return st.power.toLowerCase() === "on";
  }
  if (typeof st.power === "boolean") {
    return st.power;
  }
  if (typeof st.on === "boolean") {
    return st.on;
  }
  if (typeof st.active === "boolean") {
    return st.active;
  }
  if (typeof st.occupied === "boolean") {
    return st.occupied;
  }
  if (typeof st.locked === "boolean") {
    return !st.locked;
  }
  return Boolean(st.state);
}

function getCategoryIcon(category: IoTDevice["category"]) {
  switch (category) {
    case "light":
      return Lightbulb;
    case "tv":
      return Tv;
    case "lock":
      return Lock;
    case "climate":
      return Thermometer;
    case "presence_sensor":
      return Radio;
    default:
      return ToggleLeft;
  }
}

export function RoomInspectorDrawer({
  room,
  devices,
  pendingApprovals,
  canControl,
  onClose,
  onToggleDevice,
  onResolveApproval,
}: RoomInspectorDrawerProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [overrideArmed, setOverrideArmed] = useState<Record<string, boolean>>({});
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (room) {
      setLocalError(null);
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [room]);

  async function handleToggle(device: IoTDevice, override = false) {
    setLocalError(null);
    setBusyKey(device.device_key);
    try {
      await onToggleDevice(device, override);
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Failed to control device");
    } finally {
      setBusyKey(null);
    }
  }

  return (
    <dialog
      ref={dialogRef}
      className="room-drawer"
      aria-labelledby="room-drawer-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === dialogRef.current) {
          onClose();
        }
      }}
    >
      {room && (
        <div className="flex h-full w-full justify-end">
          <aside className="flex h-full w-full max-w-md flex-col border-l border-slate-800 bg-slate-950/95 shadow-2xl">
            <header className="flex items-start justify-between border-b border-slate-800 px-5 py-4">
              <div className="flex items-start gap-3">
                <span
                  className="mt-1.5 h-3.5 w-3.5 shrink-0 rounded-full ring-2 ring-white/20"
                  style={{ backgroundColor: room.color }}
                />
                <div>
                  <h2 id="room-drawer-title" className="text-lg font-semibold text-slate-100">
                    {room.name}
                  </h2>
                  <p className="text-xs text-slate-400">
                    {room.purpose || "Interactive room zone"}
                  </p>
                </div>
              </div>
              <button
                type="button"
                autoFocus
                onClick={onClose}
                aria-label="Close room inspector"
                className="rounded-lg border border-slate-800 p-1.5 text-slate-400 transition hover:bg-slate-800 hover:text-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </header>

            <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
              {localError && (
                <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
                  {localError}
                </div>
              )}

              {pendingApprovals.length > 0 && (
                <section className="space-y-2 rounded-xl border border-amber-500/30 bg-amber-500/10 p-3">
                  <div className="flex items-center gap-2 text-xs font-semibold text-amber-300">
                    <ShieldAlert className="h-4 w-4" />
                    Pending Red-Light Approvals
                  </div>
                  {pendingApprovals.map((req) => (
                    <div
                      key={req.id}
                      className="rounded-lg border border-amber-500/20 bg-slate-950/70 p-2.5 text-xs"
                    >
                      <p className="font-mono text-amber-200 break-all">{req.action}</p>
                      <p className="mt-1 text-slate-400">{req.reason}</p>
                      <div className="mt-2 flex gap-2">
                        <button
                          type="button"
                          onClick={() => onResolveApproval(req.id, true)}
                          className="inline-flex items-center gap-1 rounded-md bg-emerald-500/20 px-2.5 py-1 text-emerald-300 hover:bg-emerald-500/30"
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          Approve
                        </button>
                        <button
                          type="button"
                          onClick={() => onResolveApproval(req.id, false)}
                          className="inline-flex items-center gap-1 rounded-md bg-rose-500/20 px-2.5 py-1 text-rose-300 hover:bg-rose-500/30"
                        >
                          <XCircle className="h-3.5 w-3.5" />
                          Reject
                        </button>
                      </div>
                    </div>
                  ))}
                </section>
              )}

              <section className="space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                    Room Devices ({devices.length})
                  </h3>
                </div>

                {devices.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-slate-800 bg-slate-900/40 p-5 text-center text-xs text-slate-400">
                    No devices are pinned to this room yet. Open{" "}
                    <span className="font-medium text-sky-300">2D Studio Editor</span> to place
                    IoT devices here.
                  </div>
                ) : (
                  devices.map((device) => {
                    const Icon = getCategoryIcon(device.category);
                    const active = isDeviceActive(device);
                    const observeOnly = device.autonomy_mode === "observe_only";
                    const isLock = device.category === "lock";
                    const isBusy = busyKey === device.device_key;

                    return (
                      <div
                        key={device.device_key}
                        className={`rounded-xl border p-3.5 transition ${
                          active
                            ? "border-sky-500/40 bg-sky-500/5"
                            : "border-slate-800 bg-slate-900/70"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="flex items-start gap-3">
                            <div
                              className={`mt-0.5 flex h-9 w-9 items-center justify-center rounded-lg border ${
                                active
                                  ? "border-sky-400/50 bg-sky-500/20 text-sky-300"
                                  : "border-slate-700 bg-slate-950 text-slate-400"
                              }`}
                            >
                              <Icon className="h-4 w-4" />
                            </div>
                            <div>
                              <div className="text-sm font-medium text-slate-100">
                                {device.name}
                              </div>
                              <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px]">
                                <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                                  {device.category}
                                </span>
                                {observeOnly ? (
                                  <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-300">
                                    <Eye className="h-3 w-3" />
                                    observe_only
                                  </span>
                                ) : (
                                  <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-emerald-300">
                                    autonomous
                                  </span>
                                )}
                                {!device.is_online && (
                                  <span className="inline-flex items-center gap-1 rounded bg-slate-800 px-1.5 py-0.5 text-slate-400">
                                    <WifiOff className="h-3 w-3" />
                                    offline
                                  </span>
                                )}
                              </div>
                            </div>
                          </div>

                          {canControl && (
                            <button
                              type="button"
                              disabled={isBusy || (observeOnly && !overrideArmed[device.device_key])}
                              onClick={() => handleToggle(device, observeOnly)}
                              className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                                isLock
                                  ? "border border-amber-500/40 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25"
                                  : active
                                    ? "bg-sky-500 text-slate-950 hover:bg-sky-400"
                                    : "border border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700"
                              } disabled:cursor-not-allowed disabled:opacity-50`}
                            >
                              <Power className="h-3.5 w-3.5" />
                              {isBusy
                                ? "..."
                                : isLock
                                  ? "Request Toggle"
                                  : active
                                    ? "Turn Off"
                                    : "Turn On"}
                            </button>
                          )}
                        </div>

                        {observeOnly && canControl && (
                          <div className="mt-2.5 flex items-center justify-between rounded-lg border border-amber-500/20 bg-amber-500/5 px-2.5 py-1.5 text-[11px] text-amber-200/90">
                            <span>Protected from auto-toggle.</span>
                            <label className="inline-flex cursor-pointer items-center gap-1.5">
                              <input
                                type="checkbox"
                                checked={Boolean(overrideArmed[device.device_key])}
                                onChange={(e) =>
                                  setOverrideArmed((prev) => ({
                                    ...prev,
                                    [device.device_key]: e.target.checked,
                                  }))
                                }
                                className="rounded border-amber-500/40 bg-slate-950 text-amber-400"
                              />
                              Manual override
                            </label>
                          </div>
                        )}

                        {isLock && (
                          <p className="mt-2 text-[11px] text-amber-300/80">
                            Red-Light guard: Lock commands create an explicit approval request.
                          </p>
                        )}
                      </div>
                    );
                  })
                )}
              </section>
            </div>
          </aside>
        </div>
      )}
    </dialog>
  );
}
