import { useEffect, useState } from "react";
import type { ClientPrincipal } from "./lib/auth";
import { getMe } from "./lib/auth";
import { Login } from "./components/Login";
import { Home } from "./components/Home";
import { Glyph } from "./components/Glyph";

type Auth = { state: "loading" } | { state: "anon" } | { state: "in"; user: ClientPrincipal };

/**
 * Auth gate. Reads the SWA identity from /.auth/me: anonymous visitors get the
 * login screen; signed-in users get the app. The GET /api/events routes are
 * separately gated to `authenticated` in staticwebapp.config.json, and Home
 * redirects to login if a fetch ever comes back 401.
 */
export function App(): JSX.Element {
  const [auth, setAuth] = useState<Auth>({ state: "loading" });

  useEffect(() => {
    let alive = true;
    getMe().then((user) => {
      if (!alive) return;
      setAuth(user ? { state: "in", user } : { state: "anon" });
    });
    return () => {
      alive = false;
    };
  }, []);

  if (auth.state === "loading") {
    return (
      <div className="splash">
        <Glyph size={56} live />
      </div>
    );
  }
  if (auth.state === "anon") return <Login />;
  return <Home user={auth.user} />;
}
