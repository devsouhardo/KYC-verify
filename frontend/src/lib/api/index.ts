// Real backend only — no mocks. The client hits the serverless Veritas API
// (/j/* journey, /d/* dashboard) at the base resolved in lib/journey.ts.
export { api, toJpeg, wallet } from "./client";
export type { Api } from "./client";
export * from "./types";
