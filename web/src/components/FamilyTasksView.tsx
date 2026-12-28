import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  CheckCircle2,
  ClipboardList,
  Lock,
  MessageSquareShare,
  Plus,
  Send,
  ShieldAlert,
  Trash2,
  Users,
  XCircle,
  Zap,
} from "lucide-react";
import {
  createFamilyBoardItem,
  createTask,
  deleteFamilyBoardItem,
  fetchFamilyBoard,
  fetchFamilyMembers,
  fetchFamilyRelays,
  fetchMyTasks,
  respondToFamilyRelay,
  sendFamilyRelay,
  updateTaskStatus,
} from "../lib/api";
import type {
  AgentHandshakeRecord,
  ApprovalRequest,
  FamilyBoardItem,
  FamilyBoardItemType,
  FamilyMemberPublic,
  HouseholdEvent,
  UserProfile,
  UserTask,
} from "../types";

interface FamilyTasksViewProps {
  currentUser: UserProfile;
  boardRevision: number;
  relayRevision: number;
  pendingApprovals: ApprovalRequest[];
  householdEvents: HouseholdEvent[];
  onResolveApproval: (approvalId: number, approved: boolean) => Promise<void>;
}

export function FamilyTasksView({
  currentUser,
  boardRevision,
  relayRevision,
  pendingApprovals,
  householdEvents,
  onResolveApproval,
}: FamilyTasksViewProps) {
  const [boardItems, setBoardItems] = useState<FamilyBoardItem[]>([]);
  const [members, setMembers] = useState<FamilyMemberPublic[]>([]);
  const [relays, setRelays] = useState<AgentHandshakeRecord[]>([]);
  const [tasks, setTasks] = useState<UserTask[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  // Forms
  const [boardType, setBoardType] = useState<FamilyBoardItemType>("announcement");
  const [boardTitle, setBoardTitle] = useState("");
  const [relayTargetId, setRelayTargetId] = useState<string>("");
  const [relayMessage, setRelayMessage] = useState("");
  const [relayReplies, setRelayReplies] = useState<Record<number, string>>({});
  const [taskTitle, setTaskTitle] = useState("");
  const [taskPriority, setTaskPriority] = useState(3);

  const loadAll = useCallback(async () => {
    setErrorMsg(null);
    try {
      const [bRes, mRes, rRes, tRes] = await Promise.all([
        fetchFamilyBoard("active"),
        fetchFamilyMembers(),
        fetchFamilyRelays(),
        fetchMyTasks(),
      ]);
      setBoardItems(bRes.items || []);
      const filteredMembers = (mRes.members || []).filter(
        (m) => m.id !== currentUser.id && m.role !== "kiosk",
      );
      setMembers(filteredMembers);
      setRelayTargetId((prev) => prev || (filteredMembers[0] ? String(filteredMembers[0].id) : ""));
      setRelays(rRes.relays || []);
      setTasks(tRes.tasks || []);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load family & task data.");
    }
  }, [currentUser.id]);

  useEffect(() => {
    void loadAll();
  }, [loadAll, boardRevision, relayRevision]);

  async function handleAddBoardItem(e: FormEvent) {
    e.preventDefault();
    if (!boardTitle.trim()) return;
    setErrorMsg(null);
    try {
      const res = await createFamilyBoardItem({
        item_type: boardType,
        title: boardTitle.trim(),
      });
      setBoardItems((prev) => [...prev, res.item]);
      setBoardTitle("");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not add board note.");
    }
  }

  async function handleDeleteBoard(id: number) {
    setErrorMsg(null);
    try {
      await deleteFamilyBoardItem(id);
      setBoardItems((prev) => prev.filter((i) => i.id !== id));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not remove board note.");
    }
  }

  async function handleSendRelay(e: FormEvent) {
    e.preventDefault();
    if (!relayTargetId || !relayMessage.trim()) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await sendFamilyRelay({
        to_user_id: Number(relayTargetId),
        intent: "household_coordination",
        message: relayMessage.trim(),
      });
      setRelays((prev) => [res.handshake, ...prev]);
      setRelayMessage("");
      setNoticeMsg(`Relay sent (${res.delivery_status}).`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not send agent relay.");
    }
  }

  async function handleReplyRelay(handshakeId: number) {
    const reply = (relayReplies[handshakeId] || "").trim();
    if (!reply) return;
    setErrorMsg(null);
    try {
      const res = await respondToFamilyRelay(handshakeId, reply);
      setRelays((prev) =>
        prev.map((r) => (r.id === handshakeId ? res.handshake : r)),
      );
      setRelayReplies((prev) => ({ ...prev, [handshakeId]: "" }));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not respond to relay.");
    }
  }

  async function handleAddTask(e: FormEvent) {
    e.preventDefault();
    if (!taskTitle.trim()) return;
    setErrorMsg(null);
    try {
      const res = await createTask({
        title: taskTitle.trim(),
        priority: taskPriority,
      });
      setTasks((prev) => [res.task, ...prev]);
      setTaskTitle("");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not create task.");
    }
  }

  async function handleToggleTask(task: UserTask) {
    const nextStatus = task.status === "completed" ? "pending" : "completed";
    setErrorMsg(null);
    try {
      const res = await updateTaskStatus(task.id, nextStatus);
      setTasks((prev) => prev.map((t) => (t.id === task.id ? res.task : t)));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not update task.");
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

      <div className="grid gap-4 xl:grid-cols-2">
        {/* Shared Family Board */}
        <section className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
          <div className="flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <Users className="h-4 w-4 text-sky-400" />
              Shared Family Board
            </h2>
            <span className="rounded-full bg-sky-500/15 px-2 py-0.5 text-[10px] font-medium text-sky-300">
              Live Household Sync
            </span>
          </div>

          <form onSubmit={handleAddBoardItem} className="flex flex-wrap gap-2">
            <select
              value={boardType}
              onChange={(e) => setBoardType(e.target.value as FamilyBoardItemType)}
              className="rounded-xl border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-200 outline-none"
            >
              <option value="announcement">Announcement</option>
              <option value="event">Event</option>
              <option value="shopping">Shopping</option>
              <option value="presence">Presence</option>
            </select>
            <input
              type="text"
              dir="auto"
              value={boardTitle}
              onChange={(e) => setBoardTitle(e.target.value)}
              placeholder="Add shared note for household..."
              className="flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-sky-500"
            />
            <button
              type="submit"
              className="inline-flex items-center gap-1 rounded-xl bg-sky-500 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-sky-400"
            >
              <Plus className="h-3.5 w-3.5" />
              Add
            </button>
          </form>

          <div className="space-y-2 max-h-64 overflow-y-auto">
            {boardItems.length === 0 ? (
              <p className="py-4 text-center text-xs text-slate-500">No active family board notes.</p>
            ) : (
              boardItems.map((item) => (
                <div
                  key={item.id}
                  className="flex items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-950/75 px-3 py-2.5 text-xs"
                >
                  <div className="min-w-0">
                    <span className="mr-2 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-sky-300">
                      {item.item_type}
                    </span>
                    <span dir="auto" className="text-slate-100">
                      {item.title}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleDeleteBoard(item.id)}
                    aria-label="Remove board item"
                    className="shrink-0 rounded-lg p-1 text-slate-500 hover:bg-rose-500/15 hover:text-rose-400"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))
            )}
          </div>
        </section>

        {/* Agent-to-Agent Relay */}
        <section className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <MessageSquareShare className="h-4 w-4 text-violet-400" />
            Agent-to-Agent Relay
          </h2>

          <form onSubmit={handleSendRelay} className="space-y-2">
            <select
              value={relayTargetId}
              onChange={(e) => setRelayTargetId(e.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200 outline-none focus:border-violet-500"
            >
              {members.length === 0 ? (
                <option value="">No other approved family members yet</option>
              ) : (
                members.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.display_name} ({m.username || `user_${m.id}`})
                  </option>
                ))
              )}
            </select>
            <div className="flex gap-2">
              <input
                type="text"
                dir="auto"
                value={relayMessage}
                onChange={(e) => setRelayMessage(e.target.value)}
                placeholder="Ask their Jarvis (respects DND & persona)..."
                className="flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-violet-500"
              />
              <button
                type="submit"
                disabled={!relayTargetId || !relayMessage.trim()}
                className="inline-flex items-center gap-1 rounded-xl bg-violet-500 px-3 py-2 text-xs font-semibold text-white hover:bg-violet-400 disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                Relay
              </button>
            </div>
          </form>

          <div className="space-y-2 max-h-64 overflow-y-auto">
            {relays.length === 0 ? (
              <p className="py-4 text-center text-xs text-slate-500">No inter-agent handshakes yet.</p>
            ) : (
              relays.map((r) => {
                const isRecipient = r.to_user_id === currentUser.id;
                const canReply = isRecipient && r.status !== "answered";
                return (
                  <div
                    key={r.id}
                    className="space-y-1.5 rounded-xl border border-slate-800 bg-slate-950/75 p-3 text-xs"
                  >
                    <div className="flex items-center justify-between text-[10px] text-slate-400">
                      <span>{isRecipient ? "Incoming Handshake" : "Outgoing Handshake"}</span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 capitalize text-sky-300">
                        {r.status}
                      </span>
                    </div>
                    <p dir="auto" className="text-slate-100">
                      {r.raw_request}
                    </p>
                    {r.response_text && (
                      <p dir="auto" className="rounded-lg bg-emerald-500/10 px-2.5 py-1.5 text-emerald-200">
                        Reply: {r.response_text}
                      </p>
                    )}
                    {canReply && (
                      <div className="flex gap-2 pt-1">
                        <input
                          type="text"
                          dir="auto"
                          value={relayReplies[r.id] || ""}
                          onChange={(e) =>
                            setRelayReplies((prev) => ({ ...prev, [r.id]: e.target.value }))
                          }
                          placeholder="Write your explicit reply..."
                          className="flex-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-slate-100 outline-none"
                        />
                        <button
                          type="button"
                          onClick={() => void handleReplyRelay(r.id)}
                          className="rounded-lg bg-emerald-500/20 px-2.5 py-1 text-xs font-medium text-emerald-300 hover:bg-emerald-500/30"
                        >
                          Send Reply
                        </button>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </section>

        {/* My Private Tasks */}
        <section className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
          <div className="flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <ClipboardList className="h-4 w-4 text-emerald-400" />
              My Private Tasks
            </h2>
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
              <Lock className="h-2.5 w-2.5" />
              Private to You
            </span>
          </div>

          <form onSubmit={handleAddTask} className="flex flex-wrap gap-2">
            <input
              type="text"
              dir="auto"
              value={taskTitle}
              onChange={(e) => setTaskTitle(e.target.value)}
              placeholder="Add personal task..."
              className="flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-emerald-500"
            />
            <select
              value={taskPriority}
              onChange={(e) => setTaskPriority(Number(e.target.value))}
              className="rounded-xl border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-200 outline-none"
            >
              <option value={1}>P1</option>
              <option value={2}>P2</option>
              <option value={3}>P3</option>
              <option value={4}>P4</option>
              <option value={5}>P5</option>
            </select>
            <button
              type="submit"
              className="inline-flex items-center gap-1 rounded-xl bg-emerald-500 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
            >
              <Plus className="h-3.5 w-3.5" />
              Add
            </button>
          </form>

          <div className="space-y-2 max-h-64 overflow-y-auto">
            {tasks.length === 0 ? (
              <p className="py-4 text-center text-xs text-slate-500">No private tasks yet.</p>
            ) : (
              tasks.map((task) => {
                const done = task.status === "completed";
                return (
                  <label
                    key={task.id}
                    className={`flex cursor-pointer items-center justify-between gap-3 rounded-xl border px-3 py-2.5 text-xs transition ${
                      done
                        ? "border-slate-800/60 bg-slate-950/40 text-slate-500 line-through"
                        : "border-slate-800 bg-slate-950/80 text-slate-100 hover:border-emerald-500/40"
                    }`}
                  >
                    <span className="flex items-center gap-2.5 min-w-0">
                      <input
                        type="checkbox"
                        checked={done}
                        onChange={() => void handleToggleTask(task)}
                        className="rounded border-slate-600 bg-slate-900 text-emerald-500"
                      />
                      <span dir="auto" className="truncate">
                        {task.title}
                      </span>
                    </span>
                    <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                      P{task.priority}
                    </span>
                  </label>
                );
              })
            )}
          </div>
        </section>

        {/* Red-Light Approvals & Lock Event History */}
        <section className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <ShieldAlert className="h-4 w-4 text-amber-400" />
            Approvals &amp; Lock History
          </h2>

          {pendingApprovals.length > 0 && (
            <div className="space-y-2">
              {pendingApprovals.map((appr) => (
                <div
                  key={appr.id}
                  className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs"
                >
                  <p className="font-mono text-amber-100 break-all">{appr.action}</p>
                  <p className="mt-1 text-slate-300">{appr.reason}</p>
                  <div className="mt-2 flex gap-2">
                    <button
                      type="button"
                      onClick={() => void onResolveApproval(appr.id, true)}
                      className="inline-flex items-center gap-1 rounded-lg bg-emerald-500/20 px-2.5 py-1 text-emerald-300 hover:bg-emerald-500/30"
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      Approve
                    </button>
                    <button
                      type="button"
                      onClick={() => void onResolveApproval(appr.id, false)}
                      className="inline-flex items-center gap-1 rounded-lg bg-rose-500/20 px-2.5 py-1 text-rose-300 hover:bg-rose-500/30"
                    >
                      <XCircle className="h-3.5 w-3.5" />
                      Reject
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          <div className="space-y-2 max-h-56 overflow-y-auto">
            {householdEvents.length === 0 ? (
              <p className="py-4 text-center text-xs text-slate-500">No recent lock/household events.</p>
            ) : (
              householdEvents.slice(0, 10).map((ev, idx) => (
                <div
                  key={ev.id ?? `${ev.event_type}-${idx}`}
                  className="flex items-start gap-2 rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-2 text-xs"
                >
                  <Zap className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                  <div className="min-w-0">
                    <div className="font-medium text-slate-200">{ev.title}</div>
                    {ev.body && <div className="text-[11px] text-slate-400 truncate">{ev.body}</div>}
                  </div>
                </div>
              ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
