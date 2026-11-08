/** Shared error type for every non-2xx control-api response (docs/plan/02 §5 item 7, 08 §1). */

export interface FieldError {
  /** JSON pointer, e.g. `/max_tickets` (relative to the validated object). */
  path: string;
  message: string;
  code?: string;
}

interface ErrorEnvelope {
  error?: {
    code?: unknown;
    message?: unknown;
    details?: unknown;
    request_id?: unknown;
  };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;
  readonly requestId: string | null;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
    requestId: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }

  /** `details.errors[]` as returned by VALIDATION_ERROR, CONFIG_INVALID, ANSWER_INVALID, … */
  get fieldErrors(): FieldError[] {
    const errors = this.details.errors;
    if (!Array.isArray(errors)) return [];
    return errors
      .filter(
        (e): e is FieldError =>
          typeof e === "object" && e !== null && typeof (e as FieldError).message === "string",
      )
      .map((e) => ({ ...e, path: typeof e.path === "string" ? e.path : "" }));
  }

  /** Builds an ApiError from a parsed response body (the error envelope, or anything else). */
  static from(body: unknown, status: number): ApiError {
    const env = (typeof body === "object" && body !== null ? body : {}) as ErrorEnvelope;
    const e = env.error;
    if (e && typeof e.code === "string") {
      return new ApiError(
        status,
        e.code,
        typeof e.message === "string" ? e.message : e.code,
        typeof e.details === "object" && e.details !== null
          ? (e.details as Record<string, unknown>)
          : {},
        typeof e.request_id === "string" ? e.request_id : null,
      );
    }
    return new ApiError(status, status >= 500 ? "INTERNAL" : `HTTP_${status}`, `HTTP ${status}`);
  }
}

export function isApiError(error: unknown, code?: string): error is ApiError {
  return error instanceof ApiError && (code === undefined || error.code === code);
}

/**
 * Field errors keyed by the first segment of their JSON pointer (`/password` → `password`).
 * Used by the plain (non-rjsf) forms; rjsf forms use `toErrorSchema` in `lib/jsonPointer.ts`.
 */
export function fieldErrorMap(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError)) return {};
  const out: Record<string, string> = {};
  for (const fe of error.fieldErrors) {
    const key = fe.path.split("/").filter(Boolean)[0];
    if (key && !(key in out)) out[key] = fe.message;
  }
  return out;
}
