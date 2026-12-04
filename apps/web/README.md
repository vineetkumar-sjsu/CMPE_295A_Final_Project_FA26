# AgentMkt web app (`apps/web`, owner SP)

One React SPA for the Console (buyers), the Developer Portal and (Phase 3) Admin. It talks only to
`/api/v1` on the same origin. Spec: [docs/plan/08-web-app.md](../../docs/plan/08-web-app.md).

## Run

Node **24.22.3** (`.nvmrc`; `engine-strict=true`).

| Command | Does |
|---|---|
| `npm ci` | install exactly the locked versions |
| `npm run dev` | Vite dev server on :5173 (in `make up` it sits behind Caddy at http://localhost:8080) |
| `npm run lint` / `npm run typecheck` | ESLint / `tsc -b --noEmit` |
| `npm test` | Vitest component and unit tests (API mocked, no stack needed) |
| `npm run build` | type-check and production build to `dist/` |
| `npm run e2e` | Playwright + axe against `AM_BASE_URL` (default http://localhost:8080); skipped when the stack is down |
| `npm run gen:api` | regenerate `src/api/schema.d.ts` from `contracts/openapi/control-api.json` (never hand-edit it) |

To run the Playwright suite against **this checkout** while the stack's web container serves
another one:

```sh
npm run build
AM_WEB_API_TARGET=http://localhost:8080 npx vite preview   # :4173, proxies /api and /sandbox
AM_BASE_URL=http://127.0.0.1:4173 npm run e2e
```

`AM_E2E_RUN_TIMEOUT_MS` (default 180000) bounds how long the P1 flow waits for the run to ask for
approval and to succeed. The Support Triage flows skip themselves when that agent is not published.

## Layout

```
src/
  api/          client.ts (openapi-fetch + CSRF/401 middleware), errors.ts (ApiError), types.ts, schema.d.ts (generated)
  components/   layout, ApprovalCard, PreviewBlocks, RunTimeline, AgentCard, SchemaForm (rjsf), Modal, Tabs, Toast, …
  features/     TanStack Query hooks per feature (auth, catalog, installations, runs, approvals, developer)
  pages/        one component per route (router.tsx lists them)
  lib/          formatting, JSON pointer → rjsf errors, small hooks
  test/         fetch/EventSource doubles, fixtures, vitest setup
e2e/            Playwright specs (smoke, P1 flows) with axe checks
```

## Implementation decisions

- **API base URL.** The generated `paths` already contain the `/api/v1` prefix (the OpenAPI file is
  exported from the whole app), so the openapi-fetch client uses the page origin as `baseUrl`
  instead of the `/api/v1` written in 08 §1. Requests still go to `/api/v1/...` on the same origin.
- **CSRF and 401.** Middleware adds `X-CSRF-Token` (from the `am_csrf` cookie) to
  POST/PUT/PATCH/DELETE. Every 401 redirects to `/login?next=<path>` through a handler the router
  installs, except for the login/sign-up/cli-token calls (where 401 means "wrong password") and on
  `/login` and `/signup` themselves. `next` must be a same-origin path (`//host` is ignored).
- **Signed-out state.** `["me"]` resolves to `null` on 401 instead of erroring. `RequireAuth`
  redirects with `next`; `RequireRole` shows a "no access" panel for areas the user lacks.
- **Area switching.** The area comes from the path (`/developer*`, `/admin*`, else Console). The
  switcher only shows areas the user has the role for. Admin is a placeholder until Phase 3.
- **Query retries.** 4xx errors are never retried; network and 5xx errors are retried twice.
  Window-focus refetch is off.
- **Errors.** `ApiError` keeps `code`, `message`, `details`, `request_id`. `ErrorBanner` shows the
  message and request id. Field errors (`details.errors[].path`) go to plain form fields by their
  first pointer segment, and to rjsf through `extraErrors` (`lib/jsonPointer.ts`). A leading
  `/config` or `/answer` segment is stripped; `/` errors attach to the form root.
- **rjsf.** Core default theme, styled with CSS in `index.css` (`.rjsf …`), `showErrorList={false}`
  and `noHtml5Validate`, so ajv8 errors and server errors both show inline under the fields.
  `SchemaForm` keeps the entered values when the caller does not control `formData`, so a server
  error does not reset the form.
- **Install wizard.** Steps: Mode (only with 2+ modes), Permissions, Settings (configurable only),
  Review. Connections and Policy are Phase 2. `version_id` is the latest listed version.
  `CONFIG_INVALID` sends the user back to Settings with the messages under the fields.
- **Run now and input schemas.** `Installation` does not include its manifest, so Run now reads
  `input_schema` from the catalog detail of the agent, which describes the latest listed version.
  The button stays disabled until that has loaded. Internal agents are not in the catalog: the 404
  means "no input".
- **"Installed — open".** The detail page renders it as a link to the matching installation (found
  in `["installations"]`) rather than a disabled button, so the label is actionable.
- **Live run timeline (`features/runs/useRunEvents.ts`).** Events live in the query cache under
  `["runEvents", id]`, deduplicated by `seq`. `run_state` patches `["run", id]` and invalidates it
  (times, cost, result and error only come with the full run). A terminal state closes the
  EventSource at once. A failure counter resets on every received message, and 3 failures before a
  terminal state switch to polling `GET /runs/:id/events?after_seq` plus `GET /runs/:id` every 2 s
  until terminal. If the browser gives up on the stream (HTTP error), the hook re-opens it after
  1 s with `after_seq`, because `Last-Event-ID` is only sent on automatic reconnects. The header
  badge shows Live / Live (polling) / Ended.
- **Timeline rendering.** Every P1 event type has a renderer; unknown types show their payload.
  Consecutive `progress` events collapse into the latest. A visually hidden `aria-live="polite"`
  region announces only the newest event, so screen readers do not re-read the list.
  `attempt_started`, `attempt_finished` and `state_changed` render as dividers.
- **ApprovalCard.** Choices come from `schema.properties.choice.enum` when `x-ui == "choices"`. The
  comment box appears only if the schema has `comment`. An empty comment is omitted from the
  answer. After answering, the card shows the answered request returned by the API right away.
  On `NOT_OPEN` it shows "This request is no longer open", refetches the request and shows its
  current state. The deadline countdown updates every 15 s. Buttons stack full-width at ≤ 480 px
  through a custom `xs` breakpoint (`--breakpoint-xs: 30.0625rem`). Wide preview tables scroll
  sideways.
- **Approvals inbox.** The bell and the Open tab share `["inputRequests", {state: "open"}]` (limit
  200, polled every 10 s; "200+" when there is a next page). History merges the `answered`,
  `expired` and `cancelled` lists newest first, because the API filters one state at a time.
- **Installations list "last run".** One `GET /runs?installation_id=…&limit=1` per row; fine for the
  handful of installations a tenant has.
- **Developer pages.** The build column shows the newest uploaded version (the list is newest
  first). While building, the version and build log are refetched every 3 s, the log auto-scrolls,
  and it is fetched once more when the build ends. Certification and analytics are P2/P3.
- **API tokens.** The raw token exists only in the creation modal. Closing it clears the component
  state and the mutation result.
- **Markdown.** `react-markdown` + `rehype-sanitize`, plus **`remark-gfm` 4.0.1** (the one
  dependency added beyond 02 §4.4). Agent result summaries use GFM tables, which plain
  react-markdown shows as raw pipes. Sanitising is unchanged.
- **Accessibility.** There is a global `:focus-visible` outline and a skip link. Every input has a
  label. Tabs follow WAI-ARIA with arrow keys, and modals trap focus and close on Escape. Where a
  button needs a more specific accessible name ("Run Support Triage now"), the extra words are in
  a visually hidden span rather than `aria-label`, because axe flags `label-content-name-mismatch`.
- **Tooling.** `.prettierignore` excludes the generated `schema.d.ts`. The optional
  `AM_WEB_API_TARGET` preview proxy in `vite.config.ts` only affects `vite preview`.
- **Bundle size.** The single bundle is about 530 kB minified (rjsf and ajv), so Vite prints its
  chunk-size warning. Route-level code splitting can come later if it matters.
