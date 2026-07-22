/**
 * Time / number formatting. All timestamps from the API are epoch SECONDS
 * (floats), matching the device clock — so everything here multiplies by 1000
 * before touching Date.
 */

const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });

/** "3 minutes ago", "just now", "yesterday" — the scannable hero on each card. */
export function relTime(tsSec: number, nowMs: number = Date.now()): string {
  const s = Math.round((tsSec * 1000 - nowMs) / 1000);
  const abs = Math.abs(s);
  if (abs < 45) return abs < 5 ? "just now" : rtf.format(s, "second");
  const min = s / 60;
  if (Math.abs(min) < 45) return rtf.format(Math.round(min), "minute");
  const hr = s / 3600;
  if (Math.abs(hr) < 22) return rtf.format(Math.round(hr), "hour");
  const day = s / 86400;
  if (Math.abs(day) < 26) return rtf.format(Math.round(day), "day");
  const mon = s / 2592000;
  if (Math.abs(mon) < 11) return rtf.format(Math.round(mon), "month");
  return rtf.format(Math.round(s / 31536000), "year");
}

/** "14:32:07" — 24h clock, the precise mono subline. */
export function clockTime(tsSec: number): string {
  return new Date(tsSec * 1000).toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

/** "Thu, Jul 21 · 14:32:07" — full stamp for the player view. */
export function fullStamp(tsSec: number): string {
  const d = new Date(tsSec * 1000);
  const date = d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
  return `${date} · ${clockTime(tsSec)}`;
}

/** Duration in seconds -> "4.2s" or "1m 03s". */
export function fmtDuration(sec?: number): string {
  if (sec == null || !Number.isFinite(sec)) return "—";
  if (sec < 60) return `${sec < 10 ? sec.toFixed(1) : Math.round(sec)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}m ${String(s).padStart(2, "0")}s`;
}

/** Confidence score 0..1 -> "0.91". */
export function fmtScore(score: number): string {
  return score.toFixed(2);
}

export interface DayBucket {
  key: string;
  label: string;
}

/** Calendar-day bucket + human label ("Today" / "Yesterday" / "Mon, Jul 21"). */
export function dayBucket(tsSec: number, now: Date = new Date()): DayBucket {
  const d = new Date(tsSec * 1000);
  const key = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;

  const startOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const dayMs = 86_400_000;
  const diffDays = Math.round((startOf(now) - startOf(d)) / dayMs);

  let label: string;
  if (diffDays === 0) label = "Today";
  else if (diffDays === 1) label = "Yesterday";
  else label = d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });

  return { key, label };
}
