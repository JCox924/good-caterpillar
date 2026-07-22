import { app, HttpRequest, HttpResponseInit, InvocationContext } from "@azure/functions";
import {
  BlobSASPermissions,
  BlobServiceClient,
  SASProtocol,
  StorageSharedKeyCredential,
  generateBlobSASQueryParameters,
} from "@azure/storage-blob";
import { error } from "../lib/http";
import { EventEntity, getEventsTable } from "../lib/table";

const SAS_TTL_MS = 15 * 60 * 1000; // 15 minutes
const CLOCK_SKEW_MS = 5 * 60 * 1000; // start 5 min in the past for clock skew

/**
 * GET /api/events/{eventId}/clip  (app-facing)
 *
 * Mints a short-lived (15 min) READ SAS for the event's clip blob and
 * 302-redirects to it. Uses AZURE_BLOB_READ_CONNECTION — a read-capable
 * credential held only by this Function, entirely separate from the device's
 * write-only upload SAS.
 *
 * The blob name is resolved from the event row's clipBlobName (looked up by
 * rowKey across partitions). For Phase 1 testing without a finalized row you
 * may pass ?blob=<blobName> to bypass the lookup.
 *
 * Auth: gated by SWA built-in auth (authenticated) via staticwebapp.config.json.
 */
export async function getClipSas(request: HttpRequest, context: InvocationContext): Promise<HttpResponseInit> {
  const eventId = request.params.eventId;
  if (!eventId) {
    return error(400, "bad_request", "eventId path segment is required");
  }

  const conn = process.env.AZURE_BLOB_READ_CONNECTION;
  if (!conn) {
    context.error("AZURE_BLOB_READ_CONNECTION is not configured");
    return error(500, "server_error", "Clip access is not configured");
  }
  const containerName = process.env.AZURE_BLOB_CLIPS_CONTAINER || "clips";

  // Resolve the blob name: explicit ?blob= wins (test path), else the row.
  let blobName = request.query.get("blob") ?? undefined;
  if (!blobName) {
    try {
      const table = await getEventsTable();
      const iterator = table.listEntities<EventEntity>({
        queryOptions: { filter: `RowKey eq '${eventId.replace(/'/g, "''")}'` },
      });
      for await (const entity of iterator) {
        if (entity.clipBlobName) {
          blobName = entity.clipBlobName;
          break;
        }
      }
    } catch (err: unknown) {
      context.error("getClipSas lookup failed", err);
      return error(500, "server_error", "Failed to resolve clip");
    }
    if (!blobName) {
      return error(404, "not_found", `No clip is associated with event ${eventId}`);
    }
  }

  let service: BlobServiceClient;
  try {
    service = BlobServiceClient.fromConnectionString(conn);
  } catch (err: unknown) {
    context.error("Invalid AZURE_BLOB_READ_CONNECTION", err);
    return error(500, "server_error", "Clip access is misconfigured");
  }

  const credential = service.credential;
  if (!(credential instanceof StorageSharedKeyCredential)) {
    // SAS generation needs the account key; a SAS-only connection string can't
    // mint further SAS tokens.
    context.error("AZURE_BLOB_READ_CONNECTION must be an account-key connection string");
    return error(500, "server_error", "Clip access is misconfigured");
  }

  const startsOn = new Date(Date.now() - CLOCK_SKEW_MS);
  const expiresOn = new Date(Date.now() + SAS_TTL_MS);
  const sas = generateBlobSASQueryParameters(
    {
      containerName,
      blobName,
      permissions: BlobSASPermissions.parse("r"),
      protocol: SASProtocol.Https,
      startsOn,
      expiresOn,
    },
    credential,
  ).toString();

  const blobUrl = service.getContainerClient(containerName).getBlobClient(blobName).url;
  const location = `${blobUrl}?${sas}`;

  return {
    status: 302,
    headers: { Location: location },
  };
}

app.http("getClipSas", {
  methods: ["GET"],
  route: "events/{eventId}/clip",
  authLevel: "anonymous",
  handler: getClipSas,
});
