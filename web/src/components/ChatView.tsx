import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  Bot,
  CheckCircle2,
  Loader2,
  Mic,
  Send,
  ShieldAlert,
  Square,
  User,
  Volume2,
  XCircle,
} from "lucide-react";
import { sendChatMessage } from "../lib/api";
import {
  HttpMultipartVoiceTransport,
  type VoiceCaptureState,
  type VoiceTransport,
} from "../lib/voiceTransport";
import type { ApprovalRequest, ChatMessageItem } from "../types";

interface ChatViewProps {
  pendingApprovals: ApprovalRequest[];
  onApprovalCreated: (req: ApprovalRequest) => void;
  onResolveApproval: (approvalId: number, approved: boolean) => Promise<void>;
  voiceTransport?: VoiceTransport;
}

const SLASH_CHIPS = ["/tasks", "/board", "/trace", "/dnd on", "/dnd off"];

export function ChatView({
  pendingApprovals,
  onApprovalCreated,
  onResolveApproval,
  voiceTransport,
}: ChatViewProps) {
  const transport = useMemo(
    () => voiceTransport || new HttpMultipartVoiceTransport(),
    [voiceTransport],
  );
  const [messages, setMessages] = useState<ChatMessageItem[]>([
    {
      id: "welcome",
      role: "assistant",
      text: "Ready. Type a message in English, Persian (فارسی), or Finglish, or tap the microphone to send a voice turn.",
      timestamp: new Date().toISOString(),
      tier: "orchestrator",
    },
  ]);
  const [inputText, setInputText] = useState("");
  const [sending, setSending] = useState(false);
  const [voiceState, setVoiceState] = useState<VoiceCaptureState>("idle");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, pendingApprovals.length]);

  useEffect(() => {
    return () => {
      transport.cancelCapture();
    };
  }, [transport]);

  async function submitText(text: string) {
    const trimmed = text.trim();
    if (!trimmed || sending) return;
    setErrorMsg(null);
    setSending(true);
    const userMsg: ChatMessageItem = {
      id: `u-${Date.now()}`,
      role: "user",
      text: trimmed,
      timestamp: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setInputText("");

    try {
      const res = await sendChatMessage(trimmed);
      if (res.requires_approval && res.approval_request) {
        onApprovalCreated(res.approval_request);
      }
      setMessages((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: "assistant",
          text: res.reply || "(No response)",
          timestamp: new Date().toISOString(),
          tier: res.tier,
          approvalRequest: res.approval_request,
        },
      ]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to send chat message.");
    } finally {
      setSending(false);
    }
  }

  function handleFormSubmit(e: FormEvent) {
    e.preventDefault();
    void submitText(inputText);
  }

  async function handleVoiceButton() {
    setErrorMsg(null);
    if (voiceState === "recording") {
      setVoiceState("processing");
      try {
        const res = await transport.stopAndSend(inputText);
        setInputText("");
        setMessages((prev) => [
          ...prev,
          {
            id: `uv-${Date.now()}`,
            role: "user",
            text: res.transcript,
            timestamp: new Date().toISOString(),
            transcriptBadge: res.used_fallback ? "Offline STT Fallback" : "Voice Transcript",
            usedFallback: res.used_fallback,
          },
          {
            id: `av-${Date.now() + 1}`,
            role: "assistant",
            text: res.response || res.reply || "(No response)",
            timestamp: new Date().toISOString(),
            tier: res.tier,
            approvalRequest: res.pending_approval || res.approval_request,
          },
        ]);
        const appr = res.pending_approval || res.approval_request;
        if (res.requires_approval && appr) {
          onApprovalCreated(appr);
        }
        setVoiceState("idle");
      } catch (err) {
        setVoiceState("error");
        setErrorMsg(err instanceof Error ? err.message : "Voice upload failed.");
        window.setTimeout(() => setVoiceState("idle"), 2000);
      }
      return;
    }

    if (voiceState !== "idle") return;
    if (!transport.isSupported()) {
      setErrorMsg("Microphone recording is unavailable in this browser.");
      return;
    }

    setVoiceState("requesting_mic");
    try {
      await transport.startCapture();
      setVoiceState("recording");
    } catch (err) {
      setVoiceState("error");
      setErrorMsg(
        err instanceof Error ? err.message : "Microphone permission denied or unavailable.",
      );
      window.setTimeout(() => setVoiceState("idle"), 2000);
    }
  }

  const pendingById = useMemo(
    () => new Set(pendingApprovals.map((a) => a.id)),
    [pendingApprovals],
  );

  return (
    <div className="flex h-[calc(100vh-4.5rem)] flex-col gap-3 p-3 md:h-[calc(100vh-3.5rem)]">
      <div className="flex items-center justify-between rounded-2xl border border-slate-800 bg-slate-900/70 px-4 py-2.5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-sky-500/30 bg-sky-500/10 text-sky-400">
            <Bot className="h-4 w-4" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-slate-100">Jarvis Personal Chat</h2>
            <p className="text-[11px] text-slate-400">
              Online LLM routing · Voice-ready ({transport.mode})
            </p>
          </div>
        </div>
        <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-800 bg-slate-950 px-2.5 py-1 text-[10px] font-medium text-sky-300">
          <Volume2 className="h-3 w-3" />
          Live-Ready Transport
        </span>
      </div>

      {/* Message thread */}
      <div className="flex-1 space-y-3 overflow-y-auto rounded-2xl border border-slate-800/90 bg-slate-950/70 p-4">
        {messages.map((msg) => {
          const isUser = msg.role === "user";
          const appr = msg.approvalRequest;
          const isStillPending = appr ? pendingById.has(appr.id) : false;

          return (
            <div key={msg.id} className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
              <div
                className={`max-w-[85%] space-y-2 rounded-2xl border px-4 py-2.5 text-sm shadow-sm md:max-w-[70%] ${
                  isUser
                    ? "border-sky-500/30 bg-sky-500/15 text-slate-100"
                    : "border-slate-800 bg-slate-900/90 text-slate-200"
                }`}
              >
                <div className="flex items-center gap-2 text-[10px] text-slate-400">
                  {isUser ? <User className="h-3 w-3" /> : <Bot className="h-3 w-3 text-sky-400" />}
                  <span>{isUser ? "You" : `Jarvis${msg.tier ? ` · ${msg.tier}` : ""}`}</span>
                  {msg.transcriptBadge && (
                    <span
                      className={`rounded px-1.5 py-0.5 font-medium ${
                        msg.usedFallback
                          ? "bg-amber-500/20 text-amber-300"
                          : "bg-emerald-500/20 text-emerald-300"
                      }`}
                    >
                      {msg.transcriptBadge}
                    </span>
                  )}
                </div>

                <p dir="auto" className="whitespace-pre-wrap leading-relaxed">
                  {msg.text}
                </p>

                {appr && (
                  <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs">
                    <div className="flex items-center gap-1.5 font-semibold text-amber-300">
                      <ShieldAlert className="h-4 w-4" />
                      Red-Light Approval #{appr.id}
                    </div>
                    <p className="mt-1 font-mono text-amber-100 break-all">{appr.action}</p>
                    <p className="mt-1 text-slate-300">{appr.reason}</p>
                    {isStillPending ? (
                      <div className="mt-2.5 flex gap-2">
                        <button
                          type="button"
                          onClick={() => void onResolveApproval(appr.id, true)}
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-500/20 px-3 py-1 font-medium text-emerald-300 hover:bg-emerald-500/30"
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          Approve
                        </button>
                        <button
                          type="button"
                          onClick={() => void onResolveApproval(appr.id, false)}
                          className="inline-flex items-center gap-1 rounded-lg bg-rose-500/20 px-3 py-1 font-medium text-rose-300 hover:bg-rose-500/30"
                        >
                          <XCircle className="h-3.5 w-3.5" />
                          Reject
                        </button>
                      </div>
                    ) : (
                      <p className="mt-2 text-[11px] text-slate-400">Resolved.</p>
                    )}
                  </div>
                )}
              </div>
            </div>
          );
        })}

        {sending && (
          <div className="flex items-center gap-2 text-xs text-sky-300">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            Thinking...
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {/* Pending approvals reminder bar */}
      {pendingApprovals.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
          <ShieldAlert className="h-4 w-4 shrink-0" />
          <span className="font-medium">
            {pendingApprovals.length} pending Red-Light approval(s):
          </span>
          {pendingApprovals.slice(0, 2).map((req) => (
            <span key={req.id} className="inline-flex items-center gap-1.5 rounded-lg bg-slate-950/70 px-2 py-1">
              <span className="font-mono text-[11px]">#{req.id}</span>
              <button
                type="button"
                onClick={() => void onResolveApproval(req.id, true)}
                className="text-emerald-300 hover:underline"
              >
                Approve
              </button>
              <button
                type="button"
                onClick={() => void onResolveApproval(req.id, false)}
                className="text-rose-300 hover:underline"
              >
                Reject
              </button>
            </span>
          ))}
        </div>
      )}

      {errorMsg && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
          {errorMsg}
        </div>
      )}

      {/* Quick slash command chips */}
      <div className="flex flex-wrap gap-1.5">
        {SLASH_CHIPS.map((cmd) => (
          <button
            key={cmd}
            type="button"
            onClick={() => void submitText(cmd)}
            className="rounded-full border border-slate-800 bg-slate-900 px-3 py-1 font-mono text-[11px] text-slate-300 transition hover:border-sky-500/50 hover:text-sky-300"
          >
            {cmd}
          </button>
        ))}
      </div>

      {/* Composer */}
      <form
        onSubmit={handleFormSubmit}
        className="flex items-center gap-2 rounded-2xl border border-slate-800 bg-slate-900/90 p-2"
      >
        <button
          type="button"
          onClick={() => void handleVoiceButton()}
          disabled={voiceState === "processing" || voiceState === "requesting_mic"}
          aria-label={voiceState === "recording" ? "Stop recording and send" : "Record voice message"}
          className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl transition ${
            voiceState === "recording"
              ? "animate-pulse bg-rose-500 text-white"
              : "border border-slate-700 bg-slate-950 text-sky-300 hover:border-sky-500/50"
          } disabled:opacity-50`}
        >
          {voiceState === "processing" || voiceState === "requesting_mic" ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : voiceState === "recording" ? (
            <Square className="h-4 w-4" />
          ) : (
            <Mic className="h-4 w-4" />
          )}
        </button>

        <input
          type="text"
          dir="auto"
          value={inputText}
          onChange={(e) => setInputText(e.target.value)}
          placeholder={
            voiceState === "recording"
              ? "Recording voice turn... tap stop to send"
              : "Ask Jarvis (English / فارسی / Finglish)..."
          }
          className="flex-1 bg-transparent px-2 py-2 text-sm text-slate-100 placeholder-slate-500 outline-none"
        />

        <button
          type="submit"
          disabled={sending || !inputText.trim()}
          className="inline-flex h-10 items-center gap-1.5 rounded-xl bg-sky-500 px-4 text-xs font-semibold text-slate-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Send className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Send</span>
        </button>
      </form>
    </div>
  );
}
