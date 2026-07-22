import type { EventRecord } from "@coralcam/shared";
import { Chip } from "./Chip";
import { Thumbnail } from "./Thumbnail";
import { clockTime, fmtDuration, fmtScore, relTime } from "../lib/format";

/** One tappable event in the feed. Relative time is the hero; the rest is data. */
export function EventCard({
  event,
  nowMs,
  onOpen,
}: {
  event: EventRecord;
  nowMs: number;
  onOpen: (e: EventRecord) => void;
}): JSX.Element {
  const scorePct = Math.round(Math.max(0, Math.min(1, event.maxScore)) * 100);

  return (
    <button className="card" type="button" onClick={() => onOpen(event)}>
      <Thumbnail event={event} />

      <div className="card__body">
        <div className="card__head">
          <span className="card__rel">{relTime(event.startTs, nowMs)}</span>
          <span className="card__score" title={`Peak confidence ${fmtScore(event.maxScore)}`}>
            <span className="meter" style={{ ["--pct" as string]: `${scorePct}%` }} />
            <span className="card__scoreval">{fmtScore(event.maxScore)}</span>
          </span>
        </div>

        <time className="card__clock" dateTime={new Date(event.startTs * 1000).toISOString()}>
          {clockTime(event.startTs)}
        </time>

        <div className="card__meta">
          <span className="chips">
            {event.labels.length > 0 ? (
              event.labels.map((l) => <Chip key={l} label={l} />)
            ) : (
              <span className="chip chip--other">motion</span>
            )}
          </span>
          <span className="card__dur">{fmtDuration(event.duration)}</span>
        </div>
      </div>

      <span className="card__chev" aria-hidden="true">›</span>
    </button>
  );
}
