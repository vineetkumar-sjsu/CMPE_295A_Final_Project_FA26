import type { components } from "./schema";

type S = components["schemas"];

export type User = S["User"];
export type Role = S["Role"];
export type ApiToken = S["ApiToken"];
export type ApiTokenCreated = S["ApiTokenCreated"];
export type AgentSummary = S["AgentSummary"];
export type AgentDetail = S["AgentDetail"];
export type ManifestView = S["ManifestView"];
export type PermissionView = S["PermissionView"];
export type Pricing = S["Pricing"];
export type TrustSummary = S["TrustSummary"];
export type DeliveryMode = S["DeliveryMode"];
export type Category = S["Category"];
export type ToolDescriptorView = S["ToolDescriptorView"];
export type Installation = S["Installation"];
export type Run = S["Run"];
export type RunSummary = S["RunSummary"];
export type RunState = S["RunState"];
export type RunEvent = S["RunEvent"];
export type Trigger = S["Trigger"];
export type InputRequest = S["InputRequest"];
export type InputRequestState = S["InputRequestState"];
export type PreviewBlock = S["PreviewBlock"];
export type DeveloperAgent = S["DeveloperAgent"];
export type DeveloperVersionItem = S["DeveloperVersionItem"];
export type VersionDetail = S["VersionDetail"];

export type JsonObject = { [key: string]: unknown };

export const TERMINAL_RUN_STATES: readonly RunState[] = ["succeeded", "failed", "cancelled"];

export function isTerminal(state: string | undefined | null): boolean {
  return TERMINAL_RUN_STATES.includes(state as RunState);
}
