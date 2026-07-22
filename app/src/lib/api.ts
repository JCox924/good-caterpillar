import type { EventRecord } from "@coralcam/shared";
import { DEVICE_ID } from "../config";

/** Thrown when a gated API call comes back 401 (SWA auth expired/absent). */
export class UnauthorizedError extends Error {
  constructor() {
    super("Unauthorized");
    this.name = "UnauthorizedError";
  }
}

interface ListResponse {
  count: number;
  since: number;
  events: EventRecord[];
}

/**
 * GET /api/events?since={ts} — newest-first list.
 *
 * The GET routes are gated to the `authenticated` role in
 * staticwebapp.config.json, so an un-logged-in fetch returns 401; we surface
 * that as UnauthorizedError for the caller to redirect on.
 */
export async function fetchEvents(since = 0): Promise<EventRecord[]> {
  const res = await fetch(`/api/events?since=${encodeURIComponent(since)}`, {
    headers: { accept: "application/json" },
  });
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok) throw new Error(`Failed to load events (${res.status})`);
  const body = (await res.json()) as ListResponse;
  return body.events ?? [];
}

/**
 * URL for GET /api/events/{eventId}/clip — the endpoint 302-redirects to a
 * fresh, short-lived read SAS. Used directly as a <video> source and as an
 * "open in new tab" href. Uses the event's own deviceId, falling back to the
 * configured single device.
 */
export function clipUrl(event: EventRecord): string {
  const deviceId = event.deviceId || DEVICE_ID;
  return `/api/events/${encodeURIComponent(event.eventId)}/clip?deviceId=${encodeURIComponent(deviceId)}`;
}
