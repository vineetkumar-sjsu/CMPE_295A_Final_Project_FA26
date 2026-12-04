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

`AM_E2E_RUN_TIMEOUT_MS` (default 180000) bounds how long the P1/P2 flows wait for a run to ask for
approval and to succeed. The Support Triage flows skip themselves when that agent is not published;
the P2 flow (`e2e/p2.spec.ts`) skips when support-refund is not published (the P2 demo publishes
it). Without `AM_STRIPE_TEST_KEY` the P2 flow intercepts the one `POST /api/v1/connections` with a
test key in the browser (the broker would verify a fake key with api.stripe.com and answer
`CREDENTIAL_INVALID`); the live-key rejection still goes to the real API.

Security headers (P2-SP-05) live in `nginx.conf`, i.e. only on the built image; the dev Caddy sets
no CSP. `src/security/headers.test.ts` checks the config in `npm test`. To check a served build:

```sh
npm run build
docker run -d --rm --name am-web-csp -p 127.0.0.1:8099:8080 \
  -v "$PWD/dist:/usr/share/nginx/html:ro" -v "$PWD/nginx.conf:/etc/nginx/conf.d/default.conf:ro" \
  nginxinc/nginx-unprivileged:1.28-alpine          # or: docker build -t am-web . && docker run …
AM_WEB_STATIC_URL=http://127.0.0.1:8099 npx playwright test e2e/security.spec.ts
```

## Layout

```
src/
  api/          client.ts (openapi-fetch + CSRF/401 middleware), errors.ts (ApiError), types.ts, schema.d.ts (generated)
  components/   layout, ApprovalCard, PreviewBlocks, RunTimeline, AgentCard, SchemaForm (rjsf), Modal, Tabs, Toast, …
  features/     TanStack Query hooks per feature (auth, catalog, installations, runs, approvals, developer,
                connections, automation = schedules/webhooks/knowledge, usage = usage/audit)
  pages/        one component per route (router.tsx lists them)
  lib/          formatting, JSON pointer → rjsf errors, policy editor model (policy.ts), small hooks
  security/     header test for nginx.conf (P2-SP-05)
  test/         fetch/EventSource doubles, fixtures, vitest setup
e2e/            Playwright specs (smoke, P1 and P2 flows, security) with axe checks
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
- **Install wizard.** Steps: Mode (only with 2+ modes), Permissions, Connections (configurable mode
  with `required_connections`), Settings (configurable only), Policy, Review. The Policy step is
  shown when the agent has a side-effect permission or a `default_policy` ("only when relevant");
  it is prefilled from `default_policy` and its result is always sent as `policy`. The Connections
  step blocks Next until every required connector has an active connection and offers the inline
  "Add Stripe test key" form. `version_id` is the latest listed version. `CONFIG_INVALID` sends the
  user back to Settings and `POLICY_INVALID` back to Policy, with the messages under the fields.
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
- **Developer pages.** The build and certification columns show the newest uploaded version (the
  list is newest first). While building or certifying, the version and build log are refetched
  every 3 s, the log auto-scrolls, and it is fetched once more when the build ends. Analytics are P3.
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

## Phase 2 decisions

- **Policy editor (`lib/policy.ts`, `components/PolicyEditor.tsx`).** The editor keeps a form model
  of strings (dollars, empty = no cap/limit) so typing never loses input; `policyToForm` /
  `formToPolicy` convert to and from the `Policy` model (`*_cents` facts and the cap are entered in
  dollars and sent as integer cents, parsed without floating point). `validatePolicyForm` runs
  before saving and `POLICY_INVALID` paths map back to the same fields. The live preview uses the
  control API's wording (am_policy `rule_texts`), so it matches `effective_rules` after saving.
  Rules for tools that have facts start as "Ask when …", others as "Always ask". The tool list is
  the installation's side-effect tools (approved `tool:*` capabilities whose `/tools` entry has
  `side_effect`).
- **Platform floor rules.** In the Policy tab they are read from `effective_rules` (lines ending in
  "(platform rule)"); in the wizard and the agent detail page they come from the workaround list
  below. They are shown read-only with a lock icon and are never part of the saved policy.
- **Trust.** The card badge is "Reliability NN%" (green ≥ 0.9, amber ≥ 0.75, red below) plus
  "✓ Certified" when `cert_state = passed`; agents without `pass_k` stay "Unverified". The detail
  Trust box links to `/marketplace/:slug/versions/:version/certification` (a route 08 implies but
  does not list) for the latest listed version when it has a report.
- **Certification report.** One component for the public page and the developer version page.
  Developer trials show scenario, trial, result (forbidden effect for injections), cost, duration,
  failures and the certification run id. The run id is plain text: certification runs belong to
  the certification tenant, so `/runs/:id` is not viewable by the developer.
- **Upgrade/rollback.** The version select lists the catalog's listed versions. "Change version"
  first sends `PATCH {version_id}`; when the permissions differ the API answers
  `PERMISSIONS_NOT_APPROVED` with `missing`/`extra`, which the card shows as the diff with a
  re-approval checkbox, then re-sends with `approved_permissions` = current − extra + missing.
- **Pause/Resume.** Confirm dialog with the 08 text. Pause and Resume are separately keyed buttons
  so the DOM button is not reused (a reused button animates from white to blue and fails axe
  contrast for a moment).
- **Schedules / webhooks tabs** show a short explanation instead of the form when the agent's
  manifest (catalog detail, latest listed version) lacks the `schedule` / `webhook` trigger;
  Knowledge does the same when `knowledge:search` is not approved. Documents in `processing` are
  polled every 2 s. "Send a test ticket" opens the sandbox UI's tickets tab (where its
  "Simulate a new ticket" form is) in a new tab. The webhook secret exists only in the creation
  modal.
- **Usage.** The default range is the last 30 days including today (local dates). Days without
  runs are filled with zeros. Runs and cost are two separate single-series bar charts (no dual
  axis), each with a text summary for screen readers and a table view. "Export runs CSV" is a plain
  same-origin download link to `/api/v1/runs/export.csv` (cookie auth, GET needs no CSRF header);
  each installation row has its own CSV link.
- **Audit.** Filters are kept in the URL; the action field suggests the actions the control API
  writes; a run id is only sent once it is a full UUID.
- **Connections.** Adding a key replaces the current Stripe connection (API behaviour, stated in the
  UI). The key input is a password field and is cleared after a successful save.
- **Security (P2-SP-05).** CSP, nosniff and Referrer-Policy are in `nginx.conf` only, at server
  level with `always` (a `location` with its own `add_header` would silently drop them). ESLint
  forbids importing `react-markdown`/`rehype-raw` anywhere but `components/Markdown.tsx` and bans
  `dangerouslySetInnerHTML`, so every markdown render is sanitised. The XSS Playwright test serves
  the catalog responses from the browser so it needs no malicious published agent; it passes both
  against `vite preview` (no CSP, so sanitising alone stops it) and against the nginx build.
- **Dependencies.** None added in Phase 2.

### Workarounds (API gaps)

- **`/tools` has no `facts` / `always_requires_approval`.** 08 §3.8 builds the "Ask when <fact>"
  choices from the tool catalog's `facts`, but `ToolDescriptorView` only has name, title,
  description, risk, side_effect and connector. `lib/policy.ts` mirrors the facts
  (`TOOL_FACTS`) and the always-ask tools (`PLATFORM_APPROVAL_TOOLS`) from
  `contracts/tools/tool-catalog.yaml`, marked `// WORKAROUND:`. Adding both fields to
  `ToolDescriptorView` would remove it.
- **Knowledge upload body.** The generated type for the multipart upload is `{file: string}`; the
  client sends a real `FormData` through `bodySerializer` and passes a placeholder `body` only to
  satisfy the type (`features/automation/hooks.ts`, marked `// WORKAROUND:`). Typing the field as
  binary (`format: binary`) in the export would remove it.
