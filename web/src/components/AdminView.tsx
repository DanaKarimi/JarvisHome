import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  CheckCircle2,
  Cpu,
  Eye,
  Plus,
  ShieldAlert,
  ShieldCheck,
  Users,
} from "lucide-react";
import {
  adminApproveUser,
  adminListUsers,
  adminSetUserRole,
  adminUpsertDevice,
  fetchIoTDevices,
  updateDeviceMetadata,
} from "../lib/api";
import type {
  AnomalyAlert,
  AutonomyMode,
  DeviceCategory,
  IoTDevice,
  UserProfile,
  UserRole,
} from "../types";

interface AdminViewProps {
  anomalies: AnomalyAlert[];
  onDeviceUpdated: (device: IoTDevice) => void;
}

export function AdminView({ anomalies, onDeviceUpdated }: AdminViewProps) {
  const [users, setUsers] = useState<UserProfile[]>([]);
  const [devices, setDevices] = useState<IoTDevice[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  // Device registration form
  const [deviceKey, setDeviceKey] = useState("");
  const [deviceName, setDeviceName] = useState("");
  const [deviceRoom, setDeviceRoom] = useState("");
  const [category, setCategory] = useState<DeviceCategory>("light");
  const [driverType, setDriverType] = useState<
    "tuya_lan" | "wifi_tv" | "tablet_lock_bridge" | "presence_hook"
  >("tuya_lan");
  const [autonomyMode, setAutonomyMode] = useState<AutonomyMode>("autonomous");

  const load = useCallback(async () => {
    setErrorMsg(null);
    try {
      const [uRes, dRes] = await Promise.all([adminListUsers(), fetchIoTDevices()]);
      setUsers(uRes.users || []);
      setDevices(dRes.devices || []);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load admin console.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleApprove(uid: number) {
    setErrorMsg(null);
    try {
      const res = await adminApproveUser(uid, true);
      setUsers((prev) => prev.map((u) => (u.id === uid ? res.user : u)));
      setNoticeMsg(`Approved user ${res.user.username}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to approve user.");
    }
  }

  async function handleRoleChange(uid: number, role: UserRole) {
    setErrorMsg(null);
    try {
      const res = await adminSetUserRole(uid, role);
      setUsers((prev) => prev.map((u) => (u.id === uid ? res.user : u)));
      setNoticeMsg(`Updated ${res.user.username} role to ${role}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to change role.");
    }
  }

  async function handleAddDevice(e: FormEvent) {
    e.preventDefault();
    if (!deviceKey.trim() || !deviceName.trim()) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await adminUpsertDevice({
        device_key: deviceKey.trim(),
        name: deviceName.trim(),
        room: deviceRoom.trim() || null,
        category,
        driver_type: driverType,
        autonomy_mode: autonomyMode,
        is_online: true,
      });
      setDevices((prev) => {
        const exists = prev.some((d) => d.device_key === res.device.device_key);
        return exists
          ? prev.map((d) => (d.device_key === res.device.device_key ? res.device : d))
          : [...prev, res.device];
      });
      onDeviceUpdated(res.device);
      setDeviceKey("");
      setDeviceName("");
      setDeviceRoom("");
      setNoticeMsg(`Saved device ${res.device.name}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to register device.");
    }
  }

  async function handleToggleAutonomy(dev: IoTDevice) {
    const next: AutonomyMode =
      dev.autonomy_mode === "observe_only" ? "autonomous" : "observe_only";
    setErrorMsg(null);
    try {
      const res = await updateDeviceMetadata(dev.device_key, { autonomy_mode: next });
      setDevices((prev) =>
        prev.map((d) => (d.device_key === res.device.device_key ? res.device : d)),
      );
      onDeviceUpdated(res.device);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to update autonomy mode.");
    }
  }

  return (
    <div className="space-y-4 p-4">
      {noticeMsg && (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2 text-xs text-emerald-200">
          {noticeMsg}
        </div>
      )}
      {errorMsg && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3.5 py-2 text-xs text-rose-200">
          {errorMsg}
        </div>
      )}

      {/* Users & Role Management */}
      <section className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
          <Users className="h-4 w-4 text-sky-400" />
          Household Users &amp; Approvals
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 text-[11px] uppercase text-slate-400">
              <tr>
                <th className="py-2 pr-3">User</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Role</th>
                <th className="py-2 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {users.map((u) => (
                <tr key={u.id}>
                  <td className="py-2.5 pr-3">
                    <div className="font-medium text-slate-100">{u.display_name || u.username}</div>
                    <div className="text-[11px] text-slate-500">{u.username}</div>
                  </td>
                  <td className="py-2.5 pr-3">
                    {u.is_approved ? (
                      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                        <ShieldCheck className="h-3 w-3" />
                        Approved
                      </span>
                    ) : (
                      <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-medium text-amber-300">
                        Pending
                      </span>
                    )}
                  </td>
                  <td className="py-2.5 pr-3">
                    <select
                      value={u.role}
                      onChange={(e) => void handleRoleChange(u.id, e.target.value as UserRole)}
                      className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200 outline-none"
                    >
                      <option value="admin">admin</option>
                      <option value="member">member</option>
                      <option value="kiosk">kiosk</option>
                    </select>
                  </td>
                  <td className="py-2.5 text-right">
                    {!u.is_approved && (
                      <button
                        type="button"
                        onClick={() => void handleApprove(u.id)}
                        className="inline-flex items-center gap-1 rounded-lg bg-emerald-500/20 px-2.5 py-1 text-[11px] font-medium text-emerald-300 hover:bg-emerald-500/30"
                      >
                        <CheckCircle2 className="h-3 w-3" />
                        Approve
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* IoT Device Registry */}
      <section className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
          <Cpu className="h-4 w-4 text-emerald-400" />
          IoT Device Registry
        </h2>

        <form onSubmit={handleAddDevice} className="grid gap-2 md:grid-cols-6">
          <input
            type="text"
            value={deviceKey}
            onChange={(e) => setDeviceKey(e.target.value)}
            placeholder="device_key"
            pattern="[a-zA-Z0-9_.-]+"
            required
            className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none"
          />
          <input
            type="text"
            value={deviceName}
            onChange={(e) => setDeviceName(e.target.value)}
            placeholder="Display Name"
            required
            className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none"
          />
          <input
            type="text"
            value={deviceRoom}
            onChange={(e) => setDeviceRoom(e.target.value)}
            placeholder="Room (optional)"
            className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none"
          />
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value as DeviceCategory)}
            className="rounded-xl border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-slate-200 outline-none"
          >
            <option value="light">light</option>
            <option value="switch">switch</option>
            <option value="tv">tv</option>
            <option value="lock">lock</option>
            <option value="climate">climate</option>
            <option value="presence_sensor">presence_sensor</option>
          </select>
          <select
            value={driverType}
            onChange={(e) =>
              setDriverType(
                e.target.value as "tuya_lan" | "wifi_tv" | "tablet_lock_bridge" | "presence_hook",
              )
            }
            className="rounded-xl border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-slate-200 outline-none"
          >
            <option value="tuya_lan">tuya_lan</option>
            <option value="wifi_tv">wifi_tv</option>
            <option value="tablet_lock_bridge">tablet_lock_bridge</option>
            <option value="presence_hook">presence_hook</option>
          </select>
          <div className="flex gap-2">
            <select
              value={autonomyMode}
              onChange={(e) => setAutonomyMode(e.target.value as AutonomyMode)}
              className="flex-1 rounded-xl border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-slate-200 outline-none"
            >
              <option value="autonomous">auto</option>
              <option value="observe_only">observe</option>
            </select>
            <button
              type="submit"
              className="inline-flex items-center gap-1 rounded-xl bg-sky-500 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-sky-400"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
          </div>
        </form>

        <div className="grid gap-2 md:grid-cols-2 lg:grid-cols-3">
          {devices.map((dev) => {
            const observeOnly = dev.autonomy_mode === "observe_only";
            return (
              <div
                key={dev.device_key}
                className="flex items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-950/75 px-3 py-2.5 text-xs"
              >
                <div className="min-w-0">
                  <div className="font-medium text-slate-100 truncate">{dev.name}</div>
                  <div className="text-[11px] text-slate-500 truncate">
                    {dev.device_key} · {dev.category}
                    {dev.room ? ` · ${dev.room}` : ""}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => void handleToggleAutonomy(dev)}
                  className={`inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-[10px] font-medium ${
                    observeOnly
                      ? "bg-amber-500/15 text-amber-300"
                      : "bg-emerald-500/15 text-emerald-300"
                  }`}
                >
                  {observeOnly && <Eye className="h-3 w-3" />}
                  {dev.autonomy_mode}
                </button>
              </div>
            );
          })}
        </div>
      </section>

      {/* Household Anomaly Alerts */}
      <section className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
          <ShieldAlert className="h-4 w-4 text-rose-400" />
          Household Anomaly Alerts
        </h2>
        {anomalies.length === 0 ? (
          <p className="text-xs text-slate-500">No anomalies detected in this session.</p>
        ) : (
          <div className="space-y-2">
            {anomalies.map((al) => (
              <div
                key={al.id}
                className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-100"
              >
                <div className="font-medium">{al.reason}</div>
                <div className="text-[10px] text-rose-300/80">
                  {new Date(al.created_at).toLocaleString()}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
