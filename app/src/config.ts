/**
 * App-level configuration.
 *
 * Single-device for now: the camera reports as `funny-tornado`. Multi-device
 * selection is future scope, so the device id lives here as a constant rather
 * than in the UI.
 */
export const DEVICE_ID = "funny-tornado";

/** Full-refresh poll interval for the event list, in milliseconds. */
export const POLL_MS = 30_000;
