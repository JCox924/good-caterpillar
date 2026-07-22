import { useCallback, useEffect, useState } from "react";
import type { EventRecord } from "@coralcam/shared";
import type { ClientPrincipal } from "../lib/auth";
import { displayName, LOGOUT_URL, goToLogin } from "../lib/auth";
import { fetchEvents, UnauthorizedError } from "../lib/api";
import { DEVICE_ID, POLL_MS } from "../config";
import { EventList } from "./EventList";
import { Player } from "./Player";
import { Glyph } from "./Glyph";

type Load =
  | { state: "loading" }
  | { state: "error"; message: string }
  | { state: "ready"; events: EventRecord[] };

const EVENT_HASH = /^#event=(.+)$/;

/** Signed-in experience: header + event feed, with the clip player as an overlay view. */
export function Home({ user }: { user: ClientPrincipal }): JSX.Element {
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [selectedId, setSelectedId] = useState<string | null>(() => {
    const m = EVENT_HASH.exec(window.location.hash);
    return m ? decodeURIComponent(m[1]) : null;
  });
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [refreshing, setRefreshing] = useState(false);
  useCloseMenuOnOutsideClick();

  const load_ = useCallback(async (opts: { spinner?: boolean } = {}) => {
    if (opts.spinner) setRefreshing(true);
    try {
      const events = await fetchEvents(0);
      setLoad({ state: "ready", events });
      setNowMs(Date.now());
    } catch (err) {
      if (err instanceof UnauthorizedError) {
        goToLogin();
        return;
      }
      setLoad({ state: "error", message: err instanceof Error ? err.message : "Something went wrong" });
    } finally {
      setRefreshing(false);
    }
  }, []);

  // Initial load + polling + a slower tick so relative times stay honest.
  useEffect(() => {
    void load_();
    const poll = window.setInterval(() => void load_(), POLL_MS);
    const tick = window.setInterval(() => setNowMs(Date.now()), 20_000);
    return () => {
      window.clearInterval(poll);
      window.clearInterval(tick);
    };
  }, [load_]);

  // Back/forward: the player view is a history entry (#event=...), so the
  // Android back gesture returns to the feed instead of leaving the app.
  useEffect(() => {
    const onPop = () => {
      const m = EVENT_HASH.exec(window.location.hash);
      setSelectedId(m ? decodeURIComponent(m[1]) : null);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const openEvent = useCallback((e: EventRecord) => {
    window.history.pushState({ eventId: e.eventId }, "", `#event=${encodeURIComponent(e.eventId)}`);
    setSelectedId(e.eventId);
    window.scrollTo(0, 0);
  }, []);

  const closeEvent = useCallback(() => {
    if (EVENT_HASH.test(window.location.hash)) window.history.back();
    else setSelectedId(null);
  }, []);

  const events = load.state === "ready" ? load.events : [];
  const selected = selectedId ? events.find((e) => e.eventId === selectedId) ?? null : null;

  if (selected) {
    return <Player event={selected} nowMs={nowMs} onBack={closeEvent} />;
  }

  return (
    <div className="home">
      <header className="topbar">
        <div className="brand">
          <Glyph size={26} />
          <span className="brand__name">CoralCam</span>
        </div>
        <div className="topbar__actions">
          <button
            className={refreshing ? "iconbtn iconbtn--spin" : "iconbtn"}
            type="button"
            onClick={() => void load_({ spinner: true })}
            aria-label="Refresh"
          >
            <RefreshIcon />
          </button>
          <details className="usermenu">
            <summary className="avatar" aria-label="Account">
              {initial(displayName(user))}
            </summary>
            <div className="usermenu__pop">
              <p className="usermenu__name">{displayName(user)}</p>
              <a className="usermenu__logout" href={LOGOUT_URL}>
                Sign out
              </a>
            </div>
          </details>
        </div>
      </header>

      <div className="subbar">
        <span className="subbar__device">{DEVICE_ID}</span>
        {load.state === "ready" && (
          <span className="subbar__count">
            {load.events.length} event{load.events.length === 1 ? "" : "s"}
          </span>
        )}
      </div>

      <main className="content">
        {load.state === "loading" && <FeedSkeleton />}

        {load.state === "error" && (
          <div className="empty">
            <p className="empty__title">Couldn't load events</p>
            <p className="empty__body">{load.message}</p>
            <button className="btn btn--amber" type="button" onClick={() => void load_({ spinner: true })}>
              Try again
            </button>
          </div>
        )}

        {load.state === "ready" &&
          (load.events.length === 0 ? (
            <div className="empty">
              <Glyph size={44} />
              <p className="empty__title">No events yet</p>
              <p className="empty__body">
                When {DEVICE_ID} detects motion, clips will appear here newest first.
              </p>
            </div>
          ) : (
            <EventList events={load.events} nowMs={nowMs} onOpen={openEvent} />
          ))}
      </main>
    </div>
  );
}

/** Close the <details> account menu when clicking outside it. */
function useCloseMenuOnOutsideClick(): void {
  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      const el = document.querySelector("details.usermenu");
      if (el && el.hasAttribute("open") && !el.contains(e.target as Node)) el.removeAttribute("open");
    };
    document.addEventListener("click", onDoc);
    return () => document.removeEventListener("click", onDoc);
  }, []);
}

function initial(name: string): string {
  return (name.trim()[0] ?? "?").toUpperCase();
}

function RefreshIcon(): JSX.Element {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M3.5 12a8.5 8.5 0 0 1 14.9-5.6M20.5 12a8.5 8.5 0 0 1-14.9 5.6"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
      />
      <path d="M18.5 3v3.5H15M5.5 21v-3.5H9" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function FeedSkeleton(): JSX.Element {
  return (
    <div className="feed-wrap" aria-hidden="true">
      <div className="day">
        <div className="skel skel__label" />
        <ol className="feed">
          {[0, 1, 2, 3].map((i) => (
            <li className="feed__item" key={i}>
              <span className="feed__rail">
                <i className="node" />
              </span>
              <div className="card card--skel">
                <div className="skel skel__thumb" />
                <div className="card__body">
                  <div className="skel skel__line skel__line--lg" />
                  <div className="skel skel__line skel__line--sm" />
                  <div className="skel skel__line skel__line--md" />
                </div>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}
