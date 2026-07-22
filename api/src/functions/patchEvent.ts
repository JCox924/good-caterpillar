import { app, HttpRequest, HttpResponseInit, InvocationContext } from "@azure/functions";
import { checkDeviceKey } from "../lib/auth";
import { error, json } from "../lib/http";
import { EventEntity, fromEntity, getEventsTable } from "../lib/table";
import { validateEventFinalize } from "../lib/validate";

/**
 * PATCH /api/events/{eventId}  (Phase B: finalize)
 *
 * Device-authenticated via x-device-key. Merges endTs / duration / clipBlobName
 * (and optional thumbnailRef) into the existing row. If duration is omitted but
 * endTs is provided, it's derived from the stored startTs. Returns the updated
 * record.
 *
 * The rowKey is eventId, but a merge needs the partitionKey (deviceId) too.
 * The device knows its own id, so it must send it as the `deviceId` query
 * param (or an `x-device-id` header). We avoid a cross-partition scan on the
 * write path.
 */
export async function patchEvent(request: HttpRequest, context: InvocationContext): Promise<HttpResponseInit> {
  if (!checkDeviceKey(request)) {
    return error(401, "unauthorized", "Missing or invalid x-device-key");
  }

  const eventId = request.params.eventId;
  if (!eventId) {
    return error(400, "bad_request", "eventId path segment is required");
  }
  const deviceId = request.query.get("deviceId") ?? request.headers.get("x-device-id");
  if (!deviceId) {
    return error(400, "bad_request", "deviceId is required (query ?deviceId= or x-device-id header)");
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return error(400, "bad_request", "Body must be valid JSON");
  }

  const result = validateEventFinalize(body);
  if (!result.ok || !result.value) {
    return error(400, "validation_error", result.message ?? "Invalid finalize body");
  }
  const patch = result.value;

  try {
    const table = await getEventsTable();

    // Read the existing row so we can derive duration and return the merged
    // record (also gives a clean 404 for an unknown event).
    let existing: EventEntity;
    try {
      existing = await table.getEntity<EventEntity>(deviceId, eventId);
    } catch (err: unknown) {
      if ((err as { statusCode?: number }).statusCode === 404) {
        return error(404, "not_found", `Event ${eventId} not found for device ${deviceId}`);
      }
      throw err;
    }

    const merge: Partial<EventEntity> & { partitionKey: string; rowKey: string } = {
      partitionKey: deviceId,
      rowKey: eventId,
    };
    if (patch.endTs !== undefined) merge.endTs = patch.endTs;
    if (patch.clipBlobName !== undefined) merge.clipBlobName = patch.clipBlobName;
    if (patch.thumbnailRef !== undefined) merge.thumbnailRef = patch.thumbnailRef;
    if (patch.duration !== undefined) {
      merge.duration = patch.duration;
    } else if (patch.endTs !== undefined) {
      merge.duration = patch.endTs - Number(existing.startTs);
    }

    await table.updateEntity(merge as EventEntity, "Merge");

    const updated = await table.getEntity<EventEntity>(deviceId, eventId);
    return json(200, fromEntity(updated));
  } catch (err: unknown) {
    context.error("patchEvent failed", err);
    return error(500, "server_error", "Failed to update event");
  }
}

app.http("patchEvent", {
  methods: ["PATCH"],
  route: "events/{eventId}",
  authLevel: "anonymous",
  handler: patchEvent,
});
