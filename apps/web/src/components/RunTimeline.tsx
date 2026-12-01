import type { ReactNode } from "react";
import { Link } from "react-router";

import type { RunEvent, ToolDescriptorView } from "../api/types";
import { useTools } from "../features/catalog/hooks";
import { formatMicros, formatNumber, humanize } from "../lib/format";
import { parseCsv } from "../lib/misc";
import { Markdown } from "./Markdown";
import { Badge, type Tone } from "./ui";

type Payload = Record<string, unknown>;

const str = (v: unknown, fallback = ""): string =>
  typeof v === "string" ? v : v === null || v === undefined ? fallback : String(v);
const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);

/** Consecutive `progress` events collapse into the latest one (08 §3.5). */
export function collapseProgress(events: RunEvent[]): RunEvent[] {
  const out: RunEvent[] = [];
  for (const e of events) {
    const prev = out[out.length - 1];
    if (e.type === "progress" && prev?.type === "progress") out[out.length - 1] = e;
    else out.push(e);
  }
  return out;
}

export function llmCallText(p: Payload): string {
  const tokens = num(p.input_tokens) + num(p.output_tokens);
  return `AI call · ${str(p.profile, "?")} · ${formatNumber(tokens)} tokens · ${formatMicros(num(p.cost_micros))}`;
}

/** One-line plain-text description, used by the live region that announces new events. */
export function describeEvent(e: RunEvent, tools: Record<string, ToolDescriptorView> = {}): string {
  const p = e.payload as Payload;
  switch (e.type) {
    case "log":
      return `${humanize(str(p.level, "info"))}: ${str(p.message)}`;
    case "progress":
      return `Progress${p.percent != null ? ` ${num(p.percent)}%` : ""}: ${str(p.message)}`;
    case "metric":
      return `Metric ${str(p.name)} = ${str(p.value)}${p.unit ? ` ${str(p.unit)}` : ""}`;
    case "artifact":
      return `Artifact ${str(p.name)}`;
    case "state_changed":
      return `State changed to ${humanize(str(p.to))}`;
    case "attempt_started":
      return `Attempt ${str(p.attempt)} started`;
    case "attempt_finished":
      return `Attempt ${str(p.attempt)} finished: ${humanize(str(p.outcome))}`;
    case "llm_call":
      return llmCallText(p);
    case "tool_call":
      return `Tool ${tools[str(p.tool)]?.title ?? str(p.tool)}: ${str(p.decision)} / ${str(p.status)}`;
    case "input_requested":
      return `Input requested: ${str(p.title)}`;
    case "input_answered":
      return `Input answered: ${str(p.summary)}`;
    case "input_expired":
      return "Input request expired";
    case "input_cancelled":
      return "Input request cancelled";
    default:
      return humanize(e.type);
  }
}

const LEVEL: Record<string, { icon: string; label: string; className: string }> = {
  debug: { icon: "·", label: "Debug", className: "text-gray-600" },
  info: { icon: "ℹ", label: "Info", className: "text-blue-800" },
  warning: { icon: "⚠", label: "Warning", className: "text-amber-800" },
  error: { icon: "✖", label: "Error", className: "text-red-800" },
};

function Divider({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-center gap-3 py-1 text-xs font-medium text-gray-700">
      <span aria-hidden="true" className="h-px flex-1 bg-gray-300" />
      <span>{children}</span>
      <span aria-hidden="true" className="h-px flex-1 bg-gray-300" />
    </div>
  );
}

function Collapsible({ summary, children }: { summary: string; children: ReactNode }) {
  return (
    <details className="mt-1 text-xs">
      <summary className="cursor-pointer text-gray-700">{summary}</summary>
      <div className="mt-1">{children}</div>
    </details>
  );
}

function Json({ value }: { value: unknown }) {
  return (
    <pre className="overflow-x-auto rounded bg-gray-100 p-2 font-mono text-xs whitespace-pre-wrap">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

export function ArtifactContent({ mediaType, content }: { mediaType: string; content: string }) {
  const type = mediaType.split(";")[0]!.trim().toLowerCase();
  if (type === "text/markdown") return <Markdown>{content}</Markdown>;
  if (type === "application/json" || type.endsWith("+json")) {
    let parsed: unknown = content;
    try {
      parsed = JSON.parse(content);
    } catch {
      // show as-is
    }
    return <Json value={parsed} />;
  }
  if (type === "text/csv") {
    const [header = [], ...rows] = parseCsv(content);
    return (
      <div className="overflow-x-auto">
        <table className="min-w-full text-left text-xs">
          <thead className="bg-blue-50 text-blue-950">
            <tr>
              {header.map((h, i) => (
                <th key={i} scope="col" className="border border-gray-200 px-2 py-1">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {r.map((c, j) => (
                  <td key={j} className="border border-gray-200 px-2 py-1">
                    {c}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
  return (
    <pre className="overflow-x-auto rounded bg-gray-100 p-2 font-mono text-xs whitespace-pre-wrap">
      {content}
    </pre>
  );
}

function decisionTone(decision: string, status: string): Tone {
  if (decision === "deny" || decision === "rejected" || status === "error") return "red";
  if (decision === "pending" || status === "in_doubt" || status === "reserved") return "amber";
  if (status === "ok") return "green";
  return "gray";
}

function InputLink({ p, children }: { p: Payload; children: ReactNode }) {
  const id = str(p.input_request_id);
  return (
    <span className="text-sm">
      {children}{" "}
      {id && (
        <Link to={`/approvals/${id}`} className="text-blue-800 underline">
          Open the request
        </Link>
      )}
    </span>
  );
}

export function TimelineEvent({
  event,
  tools,
}: {
  event: RunEvent;
  tools: Record<string, ToolDescriptorView>;
}) {
  const p = event.payload as Payload;
  switch (event.type) {
    case "log": {
      const level = LEVEL[str(p.level, "info")] ?? LEVEL.info!;
      const fields = (p.fields ?? {}) as Payload;
      return (
        <div className="text-sm">
          <span className={`mr-2 font-bold ${level.className}`} aria-hidden="true">
            {level.icon}
          </span>
          <span className="sr-only">{level.label}: </span>
          <span className="break-words whitespace-pre-wrap">{str(p.message)}</span>
          {Object.keys(fields).length > 0 && (
            <Collapsible summary="Fields">
              <Json value={fields} />
            </Collapsible>
          )}
        </div>
      );
    }
    case "progress": {
      const percent = p.percent == null ? null : Math.max(0, Math.min(100, num(p.percent)));
      return (
        <div className="text-sm">
          <div className="mb-1 flex justify-between gap-2">
            <span>{str(p.message)}</span>
            {percent !== null && <span className="text-gray-700">{percent}%</span>}
          </div>
          <div
            role="progressbar"
            aria-label={str(p.message, "Progress")}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={percent ?? undefined}
            className="h-2 w-full overflow-hidden rounded bg-gray-200"
          >
            <div
              className={`h-full bg-blue-700 ${percent === null ? "w-1/3 animate-pulse" : ""}`}
              style={percent === null ? undefined : { width: `${percent}%` }}
            />
          </div>
        </div>
      );
    }
    case "metric":
      return (
        <Badge tone="purple">
          {str(p.name)}: {str(p.value)}
          {p.unit ? ` ${str(p.unit)}` : ""}
        </Badge>
      );
    case "artifact":
      return (
        <details className="rounded-md border border-gray-200 p-2 text-sm">
          <summary className="cursor-pointer font-medium">
            Artifact: {str(p.name)}{" "}
            <span className="font-normal text-gray-700">({str(p.media_type, "text/plain")})</span>
          </summary>
          <div className="mt-2">
            <ArtifactContent mediaType={str(p.media_type, "text/plain")} content={str(p.content)} />
          </div>
        </details>
      );
    case "state_changed":
      return (
        <Divider>
          {p.from ? `${humanize(str(p.from))} → ` : ""}
          {humanize(str(p.to))}
          {p.reason ? ` (${str(p.reason)})` : ""}
        </Divider>
      );
    case "attempt_started":
      return <Divider>Attempt {str(p.attempt)} started</Divider>;
    case "attempt_finished":
      return (
        <Divider>
          Attempt {str(p.attempt)} finished: {humanize(str(p.outcome))}
          {p.error_code ? ` (${str(p.error_code)})` : ""}
        </Divider>
      );
    case "llm_call":
      return <p className="text-sm text-gray-800">{llmCallText(p)}</p>;
    case "tool_call": {
      const name = str(p.tool);
      const decision = str(p.decision);
      const status = str(p.status);
      return (
        <div className="text-sm">
          <span className="font-medium">{tools[name]?.title ?? name}</span>{" "}
          <Badge tone={decisionTone(decision, status)}>
            {decision}
            {status ? ` · ${status}` : ""}
          </Badge>
          {p.error_code ? <span className="ml-2 text-red-800">{str(p.error_code)}</span> : null}
          {p.args_redacted !== undefined && p.args_redacted !== null && (
            <Collapsible summary="Arguments (redacted)">
              <Json value={p.args_redacted} />
            </Collapsible>
          )}
        </div>
      );
    }
    case "input_requested":
      return <InputLink p={p}>Asked: {str(p.title)}.</InputLink>;
    case "input_answered":
      return <InputLink p={p}>Answered: {str(p.summary)}.</InputLink>;
    case "input_expired":
      return <InputLink p={p}>A question expired without an answer.</InputLink>;
    case "input_cancelled":
      return <InputLink p={p}>A question was cancelled.</InputLink>;
    default:
      return (
        <div className="text-sm">
          <span className="font-medium">{humanize(event.type)}</span>
          <Collapsible summary="Details">
            <Json value={p} />
          </Collapsible>
        </div>
      );
  }
}

/** Ordered timeline plus a polite live region announcing the newest event. */
export function RunTimeline({ events }: { events: RunEvent[] }) {
  const tools = useTools();
  const toolMap = tools.data ?? {};
  const items = collapseProgress(events);
  const latest = events[events.length - 1];
  return (
    <>
      <div aria-live="polite" aria-atomic="true" className="sr-only" data-testid="timeline-live">
        {latest ? describeEvent(latest, toolMap) : ""}
      </div>
      {items.length === 0 ? (
        <p className="text-sm text-gray-700">No events yet.</p>
      ) : (
        <ol className="space-y-2" aria-label="Run events">
          {items.map((e) => (
            <li key={e.seq} data-type={e.type} className="flex gap-3">
              <time
                dateTime={e.occurred_at}
                className="w-16 shrink-0 pt-0.5 font-mono text-xs text-gray-700"
              >
                {new Date(e.occurred_at).toLocaleTimeString(undefined, {
                  hour: "2-digit",
                  minute: "2-digit",
                  second: "2-digit",
                  hour12: false,
                })}
              </time>
              <div className="min-w-0 flex-1">
                <TimelineEvent event={e} tools={toolMap} />
              </div>
            </li>
          ))}
        </ol>
      )}
    </>
  );
}
