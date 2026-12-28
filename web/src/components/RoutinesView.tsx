import { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  Loader2,
  RefreshCw,
  Sparkles,
  XCircle,
} from "lucide-react";
import { discoverRoutines, fetchRoutines, respondToRoutine } from "../lib/api";
import type { LearnedRoutine, RoutineStatus } from "../types";

export function RoutinesView() {
  const [routines, setRoutines] = useState<LearnedRoutine[]>([]);
  const [filter, setFilter] = useState<RoutineStatus | "all">("all");
  const [loading, setLoading] = useState(true);
  const [discovering, setDiscovering] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await fetchRoutines(filter === "all" ? undefined : filter);
      setRoutines(res.routines || []);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load routines.");
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleDiscover() {
    setDiscovering(true);
    setMessage(null);
    setErrorMsg(null);
    try {
      const res = await discoverRoutines();
      const count = res.discovered?.length || 0;
      setMessage(`Discovery finished (${count} candidate routine(s) evaluated).`);
      await load();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Discovery run failed.");
    } finally {
      setDiscovering(false);
    }
  }

  async function handleRespond(id: number, decision: "approve" | "reject") {
    setBusyId(id);
    setErrorMsg(null);
    try {
      const res = await respondToRoutine(id, decision);
      setRoutines((prev) =>
        prev.map((r) => (r.id === id ? res.routine : r)),
      );
      if (filter !== "all" && res.routine.status !== filter) {
        setRoutines((prev) => prev.filter((r) => r.id !== id));
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to update routine.");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/75 p-4">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-violet-500/30 bg-violet-500/10 text-violet-300">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-slate-100">Learned Routines Feed</h2>
            <p className="text-xs text-slate-400">
              Data-driven household habits mined locally via Ollama — approve only what fits.
            </p>
          </div>
        </div>
        <button
          type="button"
          disabled={discovering}
          onClick={() => void handleDiscover()}
          className="inline-flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950 transition hover:bg-sky-400 disabled:opacity-60"
        >
          {discovering ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <RefreshCw className="h-3.5 w-3.5" />
          )}
          Run Discovery Now
        </button>
      </div>

      <div className="flex flex-wrap gap-2">
        {(["all", "proposed", "approved", "rejected"] as const).map((tab) => (
          <button
            key={tab}
            type="button"
            onClick={() => setFilter(tab)}
            className={`rounded-full px-3.5 py-1.5 text-xs font-medium capitalize transition ${
              filter === tab
                ? "bg-sky-500/20 text-sky-300 ring-1 ring-sky-500/40"
                : "border border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
            }`}
          >
            {tab}
          </button>
        ))}
      </div>

      {message && (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2 text-xs text-emerald-200">
          {message}
        </div>
      )}
      {errorMsg && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3.5 py-2 text-xs text-rose-200">
          {errorMsg}
        </div>
      )}

      {loading ? (
        <div className="py-12 text-center text-xs text-slate-400">Loading learned routines...</div>
      ) : routines.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 p-10 text-center text-xs text-slate-400">
          No routines in this filter yet. Click <strong className="text-sky-300">Run Discovery Now</strong> once enough household events accumulate.
        </div>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {routines.map((rt) => {
            const pct = Math.round((rt.confidence || 0) * 100);
            const badgeColor =
              rt.status === "approved"
                ? "bg-emerald-500/15 text-emerald-300"
                : rt.status === "rejected"
                  ? "bg-rose-500/15 text-rose-300"
                  : "bg-amber-500/15 text-amber-300";

            return (
              <article
                key={rt.id}
                className="flex flex-col justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/80 p-4"
              >
                <div className="space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-sm font-semibold text-slate-100">{rt.title}</h3>
                    <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold capitalize ${badgeColor}`}>
                      {rt.status}
                    </span>
                  </div>
                  <p className="text-xs leading-relaxed text-slate-300">{rt.description}</p>
                  <div className="flex flex-wrap gap-2 text-[11px]">
                    <span className="rounded-lg bg-slate-950 px-2 py-1 text-sky-300">
                      Confidence: {pct}%
                    </span>
                    <span className="rounded-lg bg-slate-950 px-2 py-1 text-slate-300">
                      Evidence: {rt.evidence_count}
                    </span>
                  </div>
                  <div className="rounded-xl border border-slate-800/80 bg-slate-950/70 p-2.5 text-[11px] text-slate-400">
                    <div>
                      <strong className="text-slate-300">Trigger:</strong>{" "}
                      {JSON.stringify(rt.trigger_condition_json)}
                    </div>
                    <div className="mt-1">
                      <strong className="text-slate-300">Action:</strong>{" "}
                      {JSON.stringify(rt.suggested_action_json)}
                    </div>
                  </div>
                </div>

                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={busyId === rt.id || rt.status === "approved"}
                    onClick={() => void handleRespond(rt.id, "approve")}
                    className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-emerald-500/20 py-2 text-xs font-medium text-emerald-300 transition hover:bg-emerald-500/30 disabled:opacity-40"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Approve
                  </button>
                  <button
                    type="button"
                    disabled={busyId === rt.id || rt.status === "rejected"}
                    onClick={() => void handleRespond(rt.id, "reject")}
                    className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-rose-500/20 py-2 text-xs font-medium text-rose-300 transition hover:bg-rose-500/30 disabled:opacity-40"
                  >
                    <XCircle className="h-3.5 w-3.5" />
                    Reject
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
