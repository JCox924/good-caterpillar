/**
 * Shared domain types for the CoralCam app.
 *
 * This file is the single source of truth for the event shape and is imported
 * by BOTH the Functions API (/api) and the PWA frontend (/app) via the
 * workspace package "@coralcam/shared". It is intentionally type-only (no
 * runtime code) so it needs no build step: TypeScript reads it directly and
 * esbuild/tsc erase the `import type` at compile time.
 */

/**
 * One motion event produced by a camera device.
 *
 * Lifecycle:
 *   1. Device detects motion  -> POST /api/events  (start fields only)
 *   2. Clip finishes uploading -> PATCH /api/events/{eventId} (end fields)
 *
 * Field notes:
 *   - startTs / endTs are epoch SECONDS (floats), matching the device clock
 *     (Python time.time()), not milliseconds.
 *   - labels is the set of trigger labels seen during the event.
 *   - clipBlobName is the blob name inside the `clips` container; the frontend
 *     never gets a raw SAS — it calls GET /api/events/{eventId}/clip which
 *     mints a short-lived read SAS and redirects.
 */
export interface EventRecord {
  /** Unique id for the event; used as the Table Storage rowKey. */
  eventId: string;
  /** Which camera produced it; used as the Table Storage partitionKey. */
  deviceId: string;
  /** Epoch seconds when the event began. */
  startTs: number;
  /** Epoch seconds when the event ended (set on finalize). */
  endTs?: number;
  /** endTs - startTs, in seconds (set on finalize). */
  duration?: number;
  /** Trigger labels observed during the event (e.g. ["car", "person"]). */
  labels: string[];
  /** Highest detection score seen during the event, 0..1. */
  maxScore: number;
  /** Blob name of the uploaded clip inside the `clips` container. */
  clipBlobName?: string;
  /** Optional reference (blob name or data URI) to a thumbnail. */
  thumbnailRef?: string;
}
