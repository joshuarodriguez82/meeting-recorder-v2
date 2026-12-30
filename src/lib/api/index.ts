/**
 * Everything the window asks of the Python backend, one module per area.
 * Import from "@/lib/api"; how a request is made is in ./client.
 */
import { calendarApi } from "./calendar";
import { clientsApi } from "./clients";
import { copilotApi } from "./copilot";
import { hubApi } from "./hub";
import { insightsApi } from "./insights";
import { libraryApi } from "./library";
import { recordingApi } from "./recording";
import { searchApi } from "./search";
import { sessionsApi } from "./sessions";
import { settingsApi } from "./settings";
import { systemApi } from "./system";
import { trackingApi } from "./tracking";

export { ApiError } from "./client";
export type { ProblemDetail } from "./client";
export * from "./calendar";
export * from "./clients";
export * from "./copilot";
export * from "./format";
export * from "./hub";
export * from "./insights";
export * from "./library";
export * from "./recording";
export * from "./search";
export * from "./sessions";
export * from "./settings";
export * from "./shell";
export * from "./system";
export * from "./tracking";

export const api = {
  ...calendarApi,
  ...clientsApi,
  ...copilotApi,
  ...hubApi,
  ...insightsApi,
  ...libraryApi,
  ...recordingApi,
  ...searchApi,
  ...sessionsApi,
  ...settingsApi,
  ...systemApi,
  ...trackingApi,
};
