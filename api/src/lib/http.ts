import type { HttpResponseInit } from "@azure/functions";

/** JSON response helper with a consistent content-type. */
export function json(status: number, body: unknown): HttpResponseInit {
  return {
    status,
    headers: { "Content-Type": "application/json" },
    jsonBody: body,
  };
}

/** Standard error envelope: { error: { code, message } }. */
export function error(status: number, code: string, message: string): HttpResponseInit {
  return json(status, { error: { code, message } });
}
