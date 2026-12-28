import { useEffect, useState } from "react";
import { AuthScreen } from "./components/AuthScreen";
import { FloorplanWorkspace } from "./components/FloorplanWorkspace";
import { fetchMe, getStoredToken, setStoredToken } from "./lib/api";
import type { UserProfile } from "./types";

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
    <FloorplanWorkspace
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
