import { TableClient, TableEntity, odata } from "@azure/data-tables";
import type { EventRecord } from "@coralcam/shared";

export const EVENTS_TABLE = "events";

/**
 * Table Storage entity shape.
 *
 * Table Storage has no native array type, so `labels` (string[]) is stored as a
 * JSON string in `labelsJson`. partitionKey = deviceId, rowKey = eventId, which
 * matches the query patterns (list by app / point-update by device+event).
 */
interface EventEntity extends TableEntity {
  partitionKey: string; // deviceId
  rowKey: string; // eventId
  startTs: number;
  endTs?: number;
  duration?: number;
  labelsJson: string;
  maxScore: number;
  clipBlobName?: string;
  thumbnailRef?: string;
}

let cached: TableClient | null = null;
let ensured = false;

/**
 * Lazily construct (and cache) the TableClient from the AZURE_TABLES_CONNECTION
 * app setting, creating the table on first use. Throws if the setting is
 * missing so the caller can return a clear 500.
 */
export async function getEventsTable(): Promise<TableClient> {
  const conn = process.env.AZURE_TABLES_CONNECTION;
  if (!conn) {
    throw new Error("AZURE_TABLES_CONNECTION app setting is not configured");
  }
  if (!cached) {
    cached = TableClient.fromConnectionString(conn, EVENTS_TABLE, {
      allowInsecureConnection: conn.includes("127.0.0.1") || conn.includes("UseDevelopmentStorage"),
    });
  }
  if (!ensured) {
    // Idempotent: swallow the 409 that means the table already exists.
    try {
      await cached.createTable();
    } catch (err: unknown) {
      const status = (err as { statusCode?: number }).statusCode;
      if (status !== 409) {
        throw err;
      }
    }
    ensured = true;
  }
  return cached;
}

/** Map a domain EventRecord to its Table Storage entity. */
export function toEntity(record: EventRecord): EventEntity {
  const entity: EventEntity = {
    partitionKey: record.deviceId,
    rowKey: record.eventId,
    startTs: record.startTs,
    labelsJson: JSON.stringify(record.labels ?? []),
    maxScore: record.maxScore,
  };
  if (record.endTs !== undefined) entity.endTs = record.endTs;
  if (record.duration !== undefined) entity.duration = record.duration;
  if (record.clipBlobName !== undefined) entity.clipBlobName = record.clipBlobName;
  if (record.thumbnailRef !== undefined) entity.thumbnailRef = record.thumbnailRef;
  return entity;
}

/** Map a Table Storage entity back to a domain EventRecord. */
export function fromEntity(entity: EventEntity): EventRecord {
  let labels: string[] = [];
  try {
    const parsed = JSON.parse(entity.labelsJson ?? "[]");
    if (Array.isArray(parsed)) labels = parsed.map(String);
  } catch {
    labels = [];
  }
  const record: EventRecord = {
    eventId: entity.rowKey,
    deviceId: entity.partitionKey,
    startTs: Number(entity.startTs),
    labels,
    maxScore: Number(entity.maxScore),
  };
  if (entity.endTs !== undefined && entity.endTs !== null) record.endTs = Number(entity.endTs);
  if (entity.duration !== undefined && entity.duration !== null) record.duration = Number(entity.duration);
  if (entity.clipBlobName) record.clipBlobName = entity.clipBlobName;
  if (entity.thumbnailRef) record.thumbnailRef = entity.thumbnailRef;
  return record;
}

/**
 * List events across all devices with startTs >= since, newest first.
 *
 * Table Storage cannot sort server-side, so we filter on the server (startTs
 * ge) and sort in memory. Fine for the current scale; if the table grows large,
 * revisit with a time-bucketed partition scheme or a secondary index.
 */
export async function listEventsSince(since: number): Promise<EventRecord[]> {
  const table = await getEventsTable();
  const results: EventRecord[] = [];
  const iterator = table.listEntities<EventEntity>({
    queryOptions: { filter: odata`startTs ge ${since}` },
  });
  for await (const entity of iterator) {
    results.push(fromEntity(entity));
  }
  results.sort((a, b) => b.startTs - a.startTs);
  return results;
}

export type { EventEntity };