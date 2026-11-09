import { humanize } from "../lib/format";
import { Badge, type Tone } from "./ui";

const TONES: Record<string, Tone> = {
  pending: "gray",
  building: "blue",
  built: "green",
  failed: "red",
};

export function BuildStateBadge({ state }: { state: string }) {
  return <Badge tone={TONES[state] ?? "gray"}>{humanize(state)}</Badge>;
}
