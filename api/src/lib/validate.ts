import type { EventRecord } from "@coralcam/shared";

export interface ValidationResult<T> {
  ok: boolean;
  value?: T;
  message?: string;
}

function isFiniteNumber(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

/**
 * Validate the POST /api/events ingest body (event start).
 *
 * Required: eventId, deviceId, startTs, maxScore, labels[].
 * Optional (may arrive at start, but usually set on finalize): endTs, duration,
 * clipBlobName, thumbnailRef.
 */
export function validateEventStart(body: unknown): ValidationResult<EventRecord> {
  if (typeof body !== "object" || body === null) {
    return { ok: false, message: "Body must be a JSON object" };
  }
  const b = body as Record<string, unknown>;

  if (typeof b.eventId !== "string" || b.eventId.length === 0) {
    return { ok: false, message: "eventId (non-empty string) is required" };
  }
  if (typeof b.deviceId !== "string" || b.deviceId.length === 0) {
    return { ok: false, message: "deviceId (non-empty string) is required" };
  }
  if (!isFiniteNumber(b.startTs)) {
    return { ok: false, message: "startTs (number, epoch seconds) is required" };
  }
  if (!isFiniteNumber(b.maxScore)) {
    return { ok: false, message: "maxScore (number) is required" };
  }
  if (!Array.isArray(b.labels) || !b.labels.every((l) => typeof l === "string")) {
    return { ok: false, message: "labels (array of strings) is required" };
  }

  const record: EventRecord = {
    eventId: b.eventId,
    deviceId: b.deviceId,
    startTs: b.startTs,
    maxScore: b.maxScore,
    labels: b.labels as string[],
  };
  if (isFiniteNumber(b.endTs)) record.endTs = b.endTs;
  if (isFiniteNumber(b.duration)) record.duration = b.duration;
  if (typeof b.clipBlobName === "string") record.clipBlobName = b.clipBlobName;
  if (typeof b.thumbnailRef === "string") record.thumbnailRef = b.thumbnailRef;

  return { ok: true, value: record };
}

export interface EventFinalizePatch {
  endTs?: number;
  duration?: number;
  clipBlobName?: string;
  thumbnailRef?: string;
}

/**
 * Validate the PATCH /api/events/{eventId} finalize body.
 *
 * All fields optional but at least one must be present; unknown/invalid types
 * are rejected so a typo can't silently no-op.
 */
export function validateEventFinalize(body: unknown): ValidationResult<EventFinalizePatch> {
  if (typeof body !== "object" || body === null) {
    return { ok: false, message: "Body must be a JSON object" };
  }
  const b = body as Record<string, unknown>;
  const patch: EventFinalizePatch = {};

  if (b.endTs !== undefined) {
    if (!isFiniteNumber(b.endTs)) return { ok: false, message: "endTs must be a number" };
    patch.endTs = b.endTs;
  }
  if (b.duration !== undefined) {
    if (!isFiniteNumber(b.duration)) return { ok: false, message: "duration must be a number" };
    patch.duration = b.duration;
  }
  if (b.clipBlobName !== undefined) {
    if (typeof b.clipBlobName !== "string") return { ok: false, message: "clipBlobName must be a string" };
    patch.clipBlobName = b.clipBlobName;
  }
  if (b.thumbnailRef !== undefined) {
    if (typeof b.thumbnailRef !== "string") return { ok: false, message: "thumbnailRef must be a string" };
    patch.thumbnailRef = b.thumbnailRef;
  }

  if (Object.keys(patch).length === 0) {
    return {
      ok: false,
      message: "At least one of endTs, duration, clipBlobName, thumbnailRef is required",
    };
  }
  // Derive duration if endTs given without an explicit duration is left to the
  // caller/handler (needs startTs from the stored row).
  return { ok: true, value: patch };
}