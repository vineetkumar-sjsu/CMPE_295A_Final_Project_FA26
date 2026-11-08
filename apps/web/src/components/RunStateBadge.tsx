import type { RunState } from "../api/types";
import { humanize } from "../lib/format";
import { Badge, type Tone } from "./ui";

/** Run state colours (08 §3.5). preparing/running are animated. */
export const RUN_STATE_TONES: Record<RunState, Tone> = {
  queued: "gray",
  preparing: "blue",
  running: "blue",
  waiting_input: "amber",
  succeeded: "green",
  failed: "red",
  cancelling: "gray",
  cancelled: "gray",
};

export function RunStateBadge({ state }: { state: RunState }) {
  const animated = state === "preparing" || state === "running";
  return (
    <Badge tone={RUN_STATE_TONES[state] ?? "gray"}>
      {animated && (
        <span aria-hidden="true" className="relative flex size-2">
          <span className="absolute inline-flex size-full animate-ping rounded-full bg-blue-500 opacity-75 motion-reduce:hidden" />
          <span className="relative inline-flex size-2 rounded-full bg-blue-600" />
        </span>
      )}
      {humanize(state)}
    </Badge>
  );
}
