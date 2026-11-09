import Form from "@rjsf/core";
import type { RJSFSchema, UiSchema } from "@rjsf/utils";
import validator from "@rjsf/validator-ajv8";
import { useMemo, useState, type ReactNode } from "react";

import { ApiError } from "../api/errors";
import type { JsonObject } from "../api/types";
import { toErrorSchema } from "../lib/jsonPointer";

/**
 * rjsf form from a JSON Schema (configuration_schema, input_schema, input-request schema).
 * Field `title`s become labels, schema defaults are prefilled, ajv8 validates on submit, and
 * server `details.errors[].path` messages from `serverError` are shown under the matching fields.
 */
export function SchemaForm({
  schema,
  formData,
  onChange,
  onSubmit,
  serverError,
  serverErrorPrefix,
  idPrefix = "root",
  disabled = false,
  uiSchema,
  children,
}: {
  schema: JsonObject;
  formData?: JsonObject;
  onChange?: (data: JsonObject) => void;
  onSubmit: (data: JsonObject) => void;
  serverError?: unknown;
  /** Leading pointer segment to strip from server paths (e.g. `config`). */
  serverErrorPrefix?: string;
  idPrefix?: string;
  disabled?: boolean;
  uiSchema?: UiSchema;
  /** Submit button(s); defaults to a "Submit" button. */
  children?: ReactNode;
}) {
  // Keep the entered values across re-renders even when the caller does not control formData
  // (rjsf would otherwise recompute state from an undefined formData prop).
  const [localData, setLocalData] = useState<JsonObject | undefined>(formData);
  const extraErrors = useMemo(
    () =>
      serverError instanceof ApiError && serverError.fieldErrors.length > 0
        ? toErrorSchema(serverError.fieldErrors, serverErrorPrefix)
        : undefined,
    [serverError, serverErrorPrefix],
  );

  return (
    <Form
      className="rjsf"
      schema={schema as RJSFSchema}
      uiSchema={uiSchema}
      formData={formData ?? localData}
      validator={validator}
      idPrefix={idPrefix}
      disabled={disabled}
      extraErrors={extraErrors}
      showErrorList={false}
      noHtml5Validate
      onChange={(e) => {
        const data = (e.formData ?? {}) as JsonObject;
        setLocalData(data);
        onChange?.(data);
      }}
      onSubmit={(e) => onSubmit((e.formData ?? {}) as JsonObject)}
    >
      {children ?? (
        <button
          type="submit"
          className="mt-2 rounded-md bg-blue-700 px-3.5 py-2 text-sm font-medium text-white hover:bg-blue-800"
        >
          Submit
        </button>
      )}
    </Form>
  );
}
