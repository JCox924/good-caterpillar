import { app, HttpRequest, HttpResponseInit, InvocationContext } from "@azure/functions";
import { error, json } from "../lib/http";
import { listEventsSince } from "../lib/table";

/**
 * GET /api/events?since={ts}  (app-facing list)
 *
 * Returns events with startTs >= since, newest first. `since` is epoch seconds;
 * omitted or invalid defaults to 0 (all events).
 *
 * Auth: this route is gated by SWA's built-in auth (authenticated role) via
 * staticwebapp.config.json — there is no in-code key check here. Locally with
 * `func start` there is no gate, which is exactly what the Phase 1 curl tests
 * rely on.
 */
export async function listEvents(request: HttpRequest, context: InvocationContext): Promise<HttpResponseInit> {
  const sinceRaw = request.query.get("since");
  const since = sinceRaw !== null && sinceRaw !== "" ? Number(sinceRaw) : 0;
  if (!Number.isFinite(since)) {
    return error(400, "bad_request", "since must be a number (epoch seconds)");
  }

  try {
    const events = await listEventsSince(since);
    return json(200, { count: events.length, since, events });
  } catch (err: unknown) {
    context.error("listEvents failed", err);
    return error(500, "server_error", "Failed to list events");
  }
}

app.http("listEvents", {
  methods: ["GET"],
  route: "events",
  authLevel: "anonymous",
  handler: listEvents,
});
