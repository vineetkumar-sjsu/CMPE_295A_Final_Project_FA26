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

// Phase 2
export type Policy = S["Policy"];
export type AlwaysRule = S["AlwaysRule"];
export type FactRule = S["FactRule"];
export type ApprovalRule = AlwaysRule | FactRule;
export type WorkingHours = S["WorkingHours"];
export type PolicyResponse = S["PolicyResponse"];
export type SpendToday = S["SpendToday"];
export type Connection = S["Connection"];
export type Schedule = S["Schedule"];
export type KnowledgeDocument = S["KnowledgeDocument"];
export type WebhookEndpoint = S["WebhookEndpoint"];
export type WebhookCreated = S["WebhookCreated"];
export type UsageSummary = S["UsageSummary"];
export type AuditEvent = S["AuditEvent"];
export type CertificationReport = S["CertificationReport"];
export type CertificationTrial = S["CertificationTrial"];
export type StaticCheck = S["StaticCheck"];

export type JsonObject = { [key: string]: unknown };

export const TERMINAL_RUN_STATES: readonly RunState[] = ["succeeded", "failed", "cancelled"];

export function isTerminal(state: string | undefined | null): boolean {
  return TERMINAL_RUN_STATES.includes(state as RunState);
}
