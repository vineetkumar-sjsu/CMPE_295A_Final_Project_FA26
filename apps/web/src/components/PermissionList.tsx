import type { PermissionView } from "../api/types";
import { Badge, type Tone } from "./ui";

const RISK_ORDER = ["high", "medium", "low"] as const;
const RISK_LABEL: Record<string, string> = {
  high: "High risk",
  medium: "Medium risk",
  low: "Low risk",
};
const RISK_TONE: Record<string, Tone> = { high: "red", medium: "amber", low: "gray" };

/** Permissions grouped by risk (high, medium, low); "can change data" for side effects (08 §3.2). */
export function PermissionList({ permissions }: { permissions: PermissionView[] }) {
  if (permissions.length === 0) {
    return <p className="text-sm text-gray-800">This agent needs no permissions.</p>;
  }
  return (
    <div className="space-y-4">
      {RISK_ORDER.map((risk) => {
        const group = permissions.filter((p) => p.risk === risk);
        if (group.length === 0) return null;
        return (
          <div key={risk}>
            <h3 className="mb-2">
              <Badge tone={RISK_TONE[risk]}>{RISK_LABEL[risk]}</Badge>
            </h3>
            <ul className="space-y-2">
              {group.map((p) => (
                <li key={p.capability} className="text-sm">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-gray-950">{p.title}</span>
                    {p.side_effect && <Badge tone="amber">can change data</Badge>}
                  </div>
                  <p className="text-gray-800">{p.description}</p>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </div>
  );
}
