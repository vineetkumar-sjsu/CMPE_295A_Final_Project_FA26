import type { ErrorSchema } from "@rjsf/utils";

import type { FieldError } from "../api/errors";

/** Decodes one JSON-pointer segment (`~1` → `/`, `~0` → `~`). */
function decodeSegment(segment: string): string {
  return segment.replaceAll("~1", "/").replaceAll("~0", "~");
}

/**
 * Converts server field errors (`details.errors[] = {path: "/a/b", message}`) into an rjsf
 * `ErrorSchema` so each message shows under the matching form field. `stripPrefix` removes a
 * leading segment such as `/config` or `/answer` when the server reports paths relative to the
 * request body instead of the validated object.
 */
export function toErrorSchema(errors: FieldError[], stripPrefix?: string): ErrorSchema {
  const root: Record<string, unknown> = {};
  for (const { path, message } of errors) {
    // Empty pointers ("" or "/") are errors on the whole object (rjsf root `__errors`).
    let segments = path.split("/").filter(Boolean).map(decodeSegment);
    if (stripPrefix && segments[0] === stripPrefix) segments = segments.slice(1);
    let node = root;
    for (const segment of segments) {
      node[segment] ??= {};
      node = node[segment] as Record<string, unknown>;
    }
    const list = (node.__errors as string[] | undefined) ?? [];
    list.push(message);
    node.__errors = list;
  }
  return root as ErrorSchema;
}
