import { useState, type FormEvent } from "react";
import { Lock, Radar, ShieldCheck, UserPlus } from "lucide-react";
import { ApiError, login, register, setStoredToken } from "../lib/api";
import type { UserProfile } from "../types";

interface AuthScreenProps {
  onAuthenticated: (token: string, user: UserProfile) => void;
}

export function AuthScreen({ onAuthenticated }: AuthScreenProps) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setErrorMsg(null);
    setNoticeMsg(null);
    setSubmitting(true);

    try {
      if (mode === "login") {
        const res = await login(username.trim(), password);
        setStoredToken(res.access_token);
        onAuthenticated(res.access_token, res.user);
      } else {
        const res = await register({
          username: username.trim(),
          password,
          display_name: displayName.trim() || username.trim(),
        });
        if (res.user.is_approved) {
          setNoticeMsg(
            `Account created (${res.user.role}). Signing you into Jarvis Home Radar...`,
          );
          const loginRes = await login(username.trim(), password);
          setStoredToken(loginRes.access_token);
          onAuthenticated(loginRes.access_token, loginRes.user);
        } else {
          setNoticeMsg(
            "Registration submitted! Your account is pending admin approval before you can sign in.",
          );
          setMode("login");
          setPassword("");
        }
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setErrorMsg("Your account is pending admin approval. Please ask a household admin to approve it.");
      } else if (err instanceof Error) {
        setErrorMsg(err.message);
      } else {
        setErrorMsg("Authentication failed. Please check your credentials.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="radar-grid flex min-h-screen items-center justify-center bg-[#090d16] px-4 py-10">
      <div className="w-full max-w-md rounded-2xl border border-slate-800/90 bg-slate-900/90 p-7 shadow-2xl shadow-sky-950/30 backdrop-blur">
        <div className="mb-6 flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-sky-500/30 bg-sky-500/10 text-sky-400">
            <Radar className="h-6 w-6" />
          </div>
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-slate-100">
              Jarvis Home Radar
            </h1>
            <p className="text-xs text-slate-400">
              Interactive 2D Floorplan Studio &amp; Live Smart Home Control
            </p>
          </div>
        </div>

        <div className="mb-5 grid grid-cols-2 rounded-xl border border-slate-800 bg-slate-950/80 p-1">
          <button
            type="button"
            onClick={() => {
              setMode("login");
              setErrorMsg(null);
            }}
            className={`flex items-center justify-center gap-2 rounded-lg py-2 text-sm font-medium transition ${
              mode === "login"
                ? "bg-sky-500/20 text-sky-300 shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Lock className="h-4 w-4" />
            Sign In
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("register");
              setErrorMsg(null);
            }}
            className={`flex items-center justify-center gap-2 rounded-lg py-2 text-sm font-medium transition ${
              mode === "register"
                ? "bg-sky-500/20 text-sky-300 shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <UserPlus className="h-4 w-4" />
            Register
          </button>
        </div>

        {noticeMsg && (
          <div className="mb-4 flex items-start gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2.5 text-sm text-emerald-200">
            <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
            <span>{noticeMsg}</span>
          </div>
        )}

        {errorMsg && (
          <div className="mb-4 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3.5 py-2.5 text-sm text-rose-200">
            {errorMsg}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="auth-username" className="mb-1.5 block text-xs font-medium text-slate-300">
              Username
            </label>
            <input
              id="auth-username"
              type="text"
              required
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="e.g. household_admin"
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-slate-100 placeholder-slate-500 outline-none transition focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20"
            />
          </div>

          {mode === "register" && (
            <div>
              <label htmlFor="auth-display" className="mb-1.5 block text-xs font-medium text-slate-300">
                Display Name
              </label>
              <input
                id="auth-display"
                type="text"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="How Jarvis should address you"
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-slate-100 placeholder-slate-500 outline-none transition focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20"
              />
            </div>
          )}

          <div>
            <label htmlFor="auth-password" className="mb-1.5 block text-xs font-medium text-slate-300">
              Password
            </label>
            <input
              id="auth-password"
              type="password"
              required
              minLength={mode === "register" ? 8 : 1}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={mode === "register" ? "At least 8 characters" : "Enter password"}
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-slate-100 placeholder-slate-500 outline-none transition focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20"
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-xl bg-sky-500 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {submitting
              ? "Please wait..."
              : mode === "login"
                ? "Enter Home Radar"
                : "Create Household Account"}
          </button>
        </form>

        <p className="mt-5 text-center text-xs text-slate-500">
          {mode === "register"
            ? "First user bootstraps as admin; additional members require admin approval."
            : "Protected by JWT authentication and strict per-user isolation."}
        </p>
      </div>
    </div>
  );
}
