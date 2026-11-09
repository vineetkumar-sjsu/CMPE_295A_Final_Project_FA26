import { useState } from "react";
import { Link, useParams } from "react-router";

import { isTerminal, type Run, type RunEvent } from "../api/types";
import { ApprovalCard } from "../components/ApprovalCard";
import { ErrorBanner } from "../components/ErrorBanner";
import { Markdown } from "../components/Markdown";
import { RunStateBadge } from "../components/RunStateBadge";
import { RunTimeline } from "../components/RunTimeline";
import { Badge, Button, Card, PageHeader, Spinner } from "../components/ui";
import { useInputRequest } from "../features/approvals/hooks";
import { useCancelRun, useRun } from "../features/runs/hooks";
import { useRunEvents, type StreamMode } from "../features/runs/useRunEvents";
import {
  formatDateTime,
  formatDuration,
  formatMicros,
  humanize,
  secondsBetween,
} from "../lib/format";
import { useNow } from "../lib/misc";

function OpenRequest({ id }: { id: string }) {
  const request = useInputRequest(id);
  if (request.isPending) return <Spinner label="Loading the request…" />;
  if (request.isError) return <ErrorBanner error={request.error} />;
  return <ApprovalCard request={request.data} headingLevel={3} />;
}

const STREAM_LABEL: Record<StreamMode, { text: string; tone: "green" | "amber" | "gray" }> = {
  live: { text: "Live", tone: "green" },
  polling: { text: "Live (polling)", tone: "amber" },
  closed: { text: "Ended", tone: "gray" },
};

function RunHeader({ run }: { run: Run }) {
  const now = useNow(1000);
  const cancel = useCancelRun(run.id);
  const terminal = isTerminal(run.state);
  const duration = run.started_at
    ? formatDuration(secondsBetween(run.started_at, run.finished_at, now))
    : "—";
  return (
    <>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            <span>
              {run.agent.name} <span className="text-base text-gray-700">v{run.agent.version}</span>
            </span>
            <RunStateBadge state={run.state} />
          </span>
        }
        subtitle={
          <Link to={`/installations/${run.installation_id}`} className="text-blue-800 underline">
            Open the installation
          </Link>
        }
        actions={
          !terminal && (
            <Button
              variant="danger"
              disabled={run.state === "cancelling" || cancel.isPending}
              onClick={() => cancel.mutate()}
            >
              {run.state === "cancelling" ? "Cancelling…" : "Cancel run"}
            </Button>
          )
        }
      />
      <ErrorBanner error={cancel.error} />
      <dl className="mb-6 grid grid-cols-2 gap-x-6 gap-y-3 rounded-lg border border-gray-200 bg-white p-4 text-sm sm:grid-cols-4">
        <div>
          <dt className="text-gray-700">Attempt</dt>
          <dd className="font-medium">
            {run.current_attempt} / {run.max_attempts}
          </dd>
        </div>
        <div>
          <dt className="text-gray-700">Trigger</dt>
          <dd className="font-medium">{humanize(run.trigger)}</dd>
        </div>
        <div>
          <dt className="text-gray-700">Duration</dt>
          <dd className="font-medium">{duration}</dd>
        </div>
        <div>
          <dt className="text-gray-700">Cost</dt>
          <dd className="font-mono font-medium">{formatMicros(run.cost_micros)}</dd>
        </div>
        <div>
          <dt className="text-gray-700">Created</dt>
          <dd>{formatDateTime(run.created_at)}</dd>
        </div>
        <div>
          <dt className="text-gray-700">Started</dt>
          <dd>{formatDateTime(run.started_at)}</dd>
        </div>
        <div>
          <dt className="text-gray-700">Finished</dt>
          <dd>{formatDateTime(run.finished_at)}</dd>
        </div>
      </dl>
    </>
  );
}

function ResultPanel({ run }: { run: Run }) {
  const [raw, setRaw] = useState(false);
  const summary =
    typeof run.result?.summary_markdown === "string" ? run.result.summary_markdown : null;
  return (
    <Card aria-labelledby="result-heading" className="border-green-200">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 id="result-heading" className="text-lg font-semibold">
          Result
        </h2>
        <Button aria-expanded={raw} onClick={() => setRaw((v) => !v)}>
          {raw ? "Hide raw JSON" : "Raw JSON"}
        </Button>
      </div>
      {summary && <Markdown>{summary}</Markdown>}
      {!summary && !raw && <p className="text-sm text-gray-700">The run finished successfully.</p>}
      {raw && (
        <pre className="mt-3 overflow-x-auto rounded bg-gray-100 p-3 font-mono text-xs">
          {JSON.stringify(run.result, null, 2)}
        </pre>
      )}
    </Card>
  );
}

function ErrorPanel({ run, events }: { run: Run; events: RunEvent[] }) {
  const attempts = events.filter((e) => e.type === "attempt_finished");
  return (
    <Card aria-labelledby="error-heading" className="border-red-200">
      <h2 id="error-heading" className="mb-2 text-lg font-semibold text-red-900">
        Run failed
      </h2>
      {run.error ? (
        <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-gray-700">Code</dt>
          <dd className="font-mono">{run.error.code}</dd>
          <dt className="text-gray-700">Message</dt>
          <dd>{run.error.message}</dd>
          <dt className="text-gray-700">Retryable</dt>
          <dd>{run.error.retryable ? "Yes" : "No"}</dd>
        </dl>
      ) : (
        <p className="text-sm">No error details were recorded.</p>
      )}
      {attempts.length > 0 && (
        <>
          <h3 className="mt-4 mb-1 text-sm font-semibold">Attempts</h3>
          <ul className="text-sm">
            {attempts.map((e) => (
              <li key={e.seq}>
                Attempt {String(e.payload.attempt)}: {humanize(String(e.payload.outcome))}
                {e.payload.error_code ? ` (${String(e.payload.error_code)})` : ""}
              </li>
            ))}
          </ul>
        </>
      )}
    </Card>
  );
}

function RunView({ run }: { run: Run }) {
  const { events, mode } = useRunEvents(run.id);
  const stream = STREAM_LABEL[mode];
  return (
    <>
      <RunHeader run={run} />
      {run.open_input_request_ids.length > 0 && (
        <section aria-labelledby="open-requests" className="mb-6 space-y-3">
          <h2 id="open-requests" className="text-lg font-semibold">
            Waiting for you
          </h2>
          {run.open_input_request_ids.map((id) => (
            <OpenRequest key={id} id={id} />
          ))}
        </section>
      )}
      {run.state === "succeeded" && (
        <div className="mb-6">
          <ResultPanel run={run} />
        </div>
      )}
      {run.state === "failed" && (
        <div className="mb-6">
          <ErrorPanel run={run} events={events} />
        </div>
      )}
      <Card aria-labelledby="timeline-heading">
        <div className="mb-3 flex items-center justify-between gap-2">
          <h2 id="timeline-heading" className="text-lg font-semibold">
            Timeline
          </h2>
          <Badge tone={stream.tone}>{stream.text}</Badge>
        </div>
        <RunTimeline events={events} />
      </Card>
    </>
  );
}

export function RunPage() {
  const { id } = useParams();
  const run = useRun(id);
  if (run.isPending) return <Spinner />;
  if (run.isError) return <ErrorBanner error={run.error} title="Could not load this run" />;
  return <RunView key={run.data.id} run={run.data} />;
}
