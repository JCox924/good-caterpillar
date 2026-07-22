import { app, HttpRequest, HttpResponseInit, InvocationContext } from "@azure/functions";
import { checkDeviceKey } from "../lib/auth";
import { error, json } from "../lib/http";
import { getEventsTable, toEntity } from "../lib/table";
import { validateEventStart } from "../lib/validate";

/**
 * POST /api/events  (Phase A: ingest event start)
 *
 * Device-authenticated via x-device-key. Validates the body, writes the row
 * (create; fails 409 if the eventId already exists for that device), returns
 * 201 with the stored record.
 */
export async function postEvent(request: HttpRequest, context: InvocationContext): Promise<HttpResponseInit> {
  if (!checkDeviceKey(request)) {
    return error(401, "unauthorized", "Missing or invalid x-device-key");
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return error(400, "bad_request", "Body must be valid JSON");
  }

  const result = validateEventStart(body);
  if (!result.ok || !result.value) {
    return error(400, "validation_error", result.message ?? "Invalid event body");
  }
  const record = result.value;

  try {
    const table = await getEventsTable();
    await table.createEntity(toEntity(record));
  } catch (err: unknown) {
    const status = (err as { statusCode?: number }).statusCode;
    if (status === 409) {
      return error(409, "conflict", `Event ${record.eventId} already exists for device ${record.deviceId}`);
    }
    context.error("postEvent failed", err);
    return error(500, "server_error", "Failed to write event");
  }

  return json(201, record);
}

app.http("postEvent", {
  methods: ["POST"],
  route: "events",
  authLevel: "anonymous",
  handler: postEvent,
});
