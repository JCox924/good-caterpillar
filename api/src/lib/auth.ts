import type { HttpRequest } from "@azure/functions";
import { timingSafeEqual } from "node:crypto";

/**
 * Device-facing auth: a shared secret sent in the `x-device-key` header and
 * compared (constant-time) against the DEVICE_INGEST_KEY app setting.
 *
 * This guards the POST/PATCH ingest endpoints, which are reached directly by
 * camera devices and are marked `anonymous` to SWA's built-in auth. The
 * app-facing GET endpoints do NOT use this — they are gated by SWA's built-in
 * auth via staticwebapp.config.json instead.
 *
 * Returns true when the header matches the configured key.
 */
export function checkDeviceKey(request: HttpRequest): boolean {
  const expected = process.env.DEVICE_INGEST_KEY;
  if (!expected) {
    // Fail closed: if the secret isn't configured, reject every request rather
    // than silently allowing ingest.
    return false;
  }
  const provided = request.headers.get("x-device-key") ?? "";

  const a = Buffer.from(provided, "utf8");
  const b = Buffer.from(expected, "utf8");
  // timingSafeEqual requires equal-length buffers; length mismatch is a
  // guaranteed non-match, so short-circuit (the length is not itself secret).
  if (a.length !== b.length) {
    return false;
  }
  return timingSafeEqual(a, b);
}