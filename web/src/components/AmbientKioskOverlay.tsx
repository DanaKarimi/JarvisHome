import { useCallback, useEffect, useState } from "react";
import { Activity, Lock, Pin, Radar } from "lucide-react";
import { fetchAmbientSnapshot } from "../lib/api";
import type { AmbientSnapshot } from "../types";

interface AmbientKioskOverlayProps {
  onWake: () => void;
  refreshSignal: number;
}

export function AmbientKioskOverlay({ onWake, refreshSignal }: AmbientKioskOverlayProps) {
  const [snapshot, setSnapshot] = useState<AmbientSnapshot | null>(null);
  const [now, setNow] = useState(() => new Date());

  const loadSnapshot = useCallback(async () => {
    try {
      const data = await fetchAmbientSnapshot();
      setSnapshot(data);
    } catch {
      // Keep last valid ambient snapshot silently during brief network blips
    }
  }, []);

  useEffect(() => {
    void loadSnapshot();
    const poll = window.setInterval(() => void loadSnapshot(), 30000);
    const clock = window.setInterval(() => setNow(new Date()), 1000);
    return () => {
      window.clearInterval(poll);
      window.clearInterval(clock);
    };
  }, [loadSnapshot, refreshSignal]);

  useEffect(() => {
    const onKey = () => onWake();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onWake]);

  const tehranTime = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Tehran",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(now);

  const tehranDate = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Tehran",
    weekday: "long",
    month: "long",
    day: "numeric",
    year: "numeric",
  }).format(now);

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onWake}
      onKeyDown={onWake}
      aria-label="Ambient standby screen. Tap or press any key to wake dashboard."
      className="fixed inset-0 z-50 flex cursor-pointer flex-col justify-between bg-[#05080f] p-8 text-slate-100 sm:p-12"
    >
      <div className="flex items-center justify-between text-xs text-slate-400">
        <span className="inline-flex items-center gap-2 font-medium text-sky-400">
          <Radar className="h-4 w-4" />
          Jarvis Ambient Standby
        </span>
        <span>Tehran Time · Tap anywhere to wake</span>
      </div>

      <div className="flex flex-col items-center text-center">
        <div className="font-mono text-7xl font-light tracking-tight text-slate-100 sm:text-9xl">
          {tehranTime}
        </div>
        <div className="mt-2 text-lg text-slate-400 sm:text-2xl">{tehranDate}</div>

        {snapshot && (
          <div className="mt-8 flex flex-wrap justify-center gap-3 text-sm">
            <div className="inline-flex items-center gap-2 rounded-2xl border border-slate-800 bg-slate-900/70 px-4 py-2 text-slate-200">
              <Activity className="h-4 w-4 text-emerald-400" />
              <span>
                {snapshot.devices_summary.active} Active · {snapshot.devices_summary.online}/
                {snapshot.devices_summary.total} Online
              </span>
            </div>
            {snapshot.latest_lock_event && (
              <div className="inline-flex items-center gap-2 rounded-2xl border border-slate-800 bg-slate-900/70 px-4 py-2 text-slate-200">
                <Lock className="h-4 w-4 text-amber-400" />
                <span>
                  {snapshot.latest_lock_event.title}
                  {snapshot.latest_lock_event.body
                    ? ` · ${snapshot.latest_lock_event.body.slice(0, 42)}`
                    : ""}
                </span>
              </div>
            )}
          </div>
        )}
      </div>

      <div className="mx-auto w-full max-w-2xl">
        {snapshot && snapshot.pinned_board_items.length > 0 ? (
          <div className="rounded-2xl border border-slate-800/80 bg-slate-900/40 p-4">
            <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              <Pin className="h-3.5 w-3.5 text-sky-400" />
              Pinned Family Notes
            </div>
            <div className="flex flex-wrap gap-2">
              {snapshot.pinned_board_items.map((item) => (
                <span
                  key={item.id}
                  dir="auto"
                  className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-1.5 text-xs text-slate-200"
                >
                  {item.title}
                </span>
              ))}
            </div>
          </div>
        ) : (
          <p className="text-center text-xs text-slate-600">
            No pinned family notes on the board.
          </p>
        )}
      </div>
    </div>
  );
}
