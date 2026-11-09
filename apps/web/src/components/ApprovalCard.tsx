import { useId, useState } from "react";
import { Link } from "react-router";

import { isApiError } from "../api/errors";
import type { InputRequest, JsonObject } from "../api/types";
import { useAnswerInputRequest, useInputRequest } from "../features/approvals/hooks";
import { capitalize, formatCountdown, formatDateTime } from "../lib/format";
import { useNow } from "../lib/misc";
import { ErrorBanner } from "./ErrorBanner";
import { Markdown } from "./Markdown";
import { PreviewBlocks } from "./PreviewBlocks";
import { SchemaForm } from "./SchemaForm";
import { Badge, Button, type ButtonVariant } from "./ui";

interface ChoiceSchema {
  "x-ui"?: unknown;
  properties?: {
    choice?: { enum?: unknown[] };
    comment?: unknown;
  };
}

/** Choice values when the schema is a choices schema (`x-ui: "choices"`, 07 §3.4), else null. */
export function choicesOf(schema: JsonObject): string[] | null {
  const s = schema as ChoiceSchema;
  if (s["x-ui"] !== "choices") return null;
  const values = s.properties?.choice?.enum;
  return Array.isArray(values) ? values.map(String) : null;
}

export function choiceVariant(choice: string): ButtonVariant {
  if (choice === "approve" || choice === "yes") return "primary";
  if (choice === "reject" || choice === "no") return "danger";
  return "secondary";
}

/** Short human summary of an answer: "Approve — looks good" or "field: value, …". */
export function answerSummary(answer: JsonObject | null): string {
  if (!answer) return "";
  if (typeof answer.choice === "string") {
    const comment =
      typeof answer.comment === "string" && answer.comment ? ` — ${answer.comment}` : "";
    return `${capitalize(answer.choice)}${comment}`;
  }
  return Object.entries(answer)
    .map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join(", ");
}

const STATE_TEXT: Record<string, string> = {
  answered: "Answered",
  expired: "Expired",
  cancelled: "Cancelled",
};

/**
 * One input request (08 §3.6): header (title, agent, kind, deadline countdown), prompt, preview
 * blocks, consequence, and either choice buttons (+ optional comment) or an rjsf form.
 */
export function ApprovalCard({
  request: requestProp,
  showRunLink = false,
  headingLevel = 2,
}: {
  request: InputRequest;
  showRunLink?: boolean;
  headingLevel?: 2 | 3;
}) {
  const answer = useAnswerInputRequest(requestProp);
  const notOpen = isApiError(answer.error, "NOT_OPEN");
  // After NOT_OPEN, refresh the request to show what happened to it.
  const fresh = useInputRequest(requestProp.id, { enabled: notOpen });
  // Show the answered state right away, even before the parent list refetches.
  const request = answer.data ?? (notOpen ? fresh.data : undefined) ?? requestProp;
  const [comment, setComment] = useState("");
  const titleId = useId();
  const commentId = useId();
  const now = useNow(15_000);
  const Heading = headingLevel === 2 ? "h2" : "h3";
  const choices = choicesOf(request.schema);
  const hasComment = !!(request.schema as ChoiceSchema).properties?.comment;
  const isOpen = request.state === "open" && !notOpen;

  function sendChoice(choice: string) {
    answer.mutate(comment.trim() ? { choice, comment: comment.trim() } : { choice });
  }

  return (
    <article
      aria-labelledby={titleId}
      className="rounded-lg border border-gray-200 bg-white p-4 shadow-sm"
      data-testid="approval-card"
    >
      <header className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <Heading id={titleId} className="text-base font-semibold text-gray-950">
            {request.title}
          </Heading>
          <p className="text-sm text-gray-700">{request.agent.name}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={request.kind === "policy" ? "purple" : "blue"}>
            {request.kind === "policy" ? "Policy approval" : "Agent question"}
          </Badge>
          {request.state === "open" ? (
            <Badge tone="amber">
              <time dateTime={request.deadline_at}>
                {formatCountdown(request.deadline_at, now)}
              </time>
            </Badge>
          ) : (
            <Badge tone={request.state === "answered" ? "green" : "gray"}>
              {STATE_TEXT[request.state] ?? request.state}
            </Badge>
          )}
        </div>
      </header>

      <div className="space-y-3">
        <Markdown>{request.prompt}</Markdown>
        {request.preview && request.preview.blocks.length > 0 && (
          <PreviewBlocks blocks={request.preview.blocks} />
        )}
        {request.consequence && (
          <div
            role="note"
            className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950"
          >
            <span className="font-semibold">Warning: </span>
            {request.consequence}
          </div>
        )}
      </div>

      <div className="mt-4">
        {notOpen && (
          <p role="status" className="mb-1 text-sm font-medium text-gray-800">
            This request is no longer open.
          </p>
        )}
        {notOpen && request.state === "open" ? null : !isOpen ? (
          <p className="text-sm text-gray-800">
            {STATE_TEXT[request.state] ?? request.state}
            {request.answered_at && ` ${formatDateTime(request.answered_at)}`}
            {request.answer && (
              <>
                : <span className="font-medium">{answerSummary(request.answer)}</span>
              </>
            )}
          </p>
        ) : choices ? (
          <div>
            {hasComment && (
              <div className="mb-3">
                <label htmlFor={commentId} className="mb-1 block text-sm font-medium text-gray-900">
                  Add a comment (optional)
                </label>
                <textarea
                  id={commentId}
                  value={comment}
                  maxLength={1000}
                  rows={2}
                  onChange={(e) => setComment(e.target.value)}
                  className="block w-full rounded-md border border-gray-400 px-3 py-2 text-sm"
                />
              </div>
            )}
            <div className="flex flex-col gap-2 xs:flex-row xs:flex-wrap">
              {choices.map((choice) => (
                <Button
                  key={choice}
                  variant={choiceVariant(choice)}
                  className="w-full xs:w-auto"
                  disabled={answer.isPending}
                  onClick={() => sendChoice(choice)}
                >
                  {capitalize(choice)}
                </Button>
              ))}
            </div>
          </div>
        ) : (
          <SchemaForm
            schema={request.schema}
            idPrefix={`answer-${request.id}`}
            serverError={answer.error}
            serverErrorPrefix="answer"
            disabled={answer.isPending}
            onSubmit={(data) => answer.mutate(data)}
          >
            <Button
              type="submit"
              variant="primary"
              className="w-full xs:w-auto"
              disabled={answer.isPending}
            >
              {answer.isPending ? "Submitting…" : "Submit"}
            </Button>
          </SchemaForm>
        )}
        {!notOpen && (
          <ErrorBanner error={isApiError(answer.error, "ANSWER_INVALID") ? null : answer.error} />
        )}
      </div>

      {showRunLink && (
        <p className="mt-3 text-sm">
          <Link to={`/runs/${request.run_id}`} className="text-blue-800 underline">
            View the run
          </Link>
        </p>
      )}
    </article>
  );
}
