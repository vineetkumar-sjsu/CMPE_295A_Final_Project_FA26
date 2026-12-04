import { ApiError } from "../api/errors";

/** Shows an error message plus the request id (docs/plan/08 §1). Renders nothing for null. */
export function ErrorBanner({ error, title }: { error: unknown; title?: string }) {
  if (!error) return null;
  const message =
    error instanceof Error
      ? error.message
      : typeof error === "string"
        ? error
        : "Something went wrong";
  const requestId = error instanceof ApiError ? error.requestId : null;
  return (
    <div
      role="alert"
      className="my-4 rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-900"
    >
      {title && <p className="font-semibold">{title}</p>}
      <p>{message}</p>
      {requestId && (
        <p className="mt-1 text-xs text-red-800">
          Request id: <code className="font-mono">{requestId}</code>
        </p>
      )}
    </div>
  );
}
