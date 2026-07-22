import type { EventRecord } from "@coralcam/shared";
import { EventCard } from "./EventCard";
import { dayBucket } from "../lib/format";

interface Group {
  key: string;
  label: string;
  events: EventRecord[];
}

/** Group an already-newest-first list into calendar-day sections, order kept. */
function groupByDay(events: EventRecord[], now: Date): Group[] {
  const groups: Group[] = [];
  let current: Group | null = null;
  for (const e of events) {
    const { key, label } = dayBucket(e.startTs, now);
    if (!current || current.key !== key) {
      current = { key, label, events: [] };
      groups.push(current);
    }
    current.events.push(e);
  }
  return groups;
}

/**
 * The event feed: a vertical time-rail with a node per event, sectioned by day.
 * The single most-recent event's node pulses to signal "live". `onOpen` opens
 * the player.
 */
export function EventList({
  events,
  nowMs,
  onOpen,
}: {
  events: EventRecord[];
  nowMs: number;
  onOpen: (e: EventRecord) => void;
}): JSX.Element {
  const groups = groupByDay(events, new Date(nowMs));
  let globalIndex = 0;

  return (
    <div className="feed-wrap">
      {groups.map((group) => (
        <section className="day" key={group.key}>
          <h2 className="day__label">{group.label}</h2>
          <ol className="feed">
            {group.events.map((event) => {
              const isLive = globalIndex === 0;
              globalIndex += 1;
              return (
                <li className="feed__item" key={`${event.deviceId}:${event.eventId}`}>
                  <span className="feed__rail" aria-hidden="true">
                    <i className={isLive ? "node node--live" : "node"} />
                  </span>
                  <EventCard event={event} nowMs={nowMs} onOpen={onOpen} />
                </li>
              );
            })}
          </ol>
        </section>
      ))}
    </div>
  );
}
