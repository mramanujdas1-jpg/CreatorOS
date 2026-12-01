# CreatorOS repository audit

Audit date: 2026-12-01

This inventory reflects the checked-in source and local configuration. External OAuth providers, Clerk production settings, and live deployments were not contacted. No secrets or local database contents were inspected.

## Working features found

- **Authentication and account roles:** Clerk session tokens are verified by the FastAPI backend. Creator and seller roles are chosen during onboarding; API routes use role dependencies and user-scoped database queries.
- **Media library:** uploads are checked against size, extension, and file signatures, stored outside the web root, and served through signed URLs. Media metadata and per-user folders are supported.
- **AI content tools:** Gemini is called server-side for content generation, media tag suggestions, edit plans, and subtitle transcription. A per-user rate check exists in the Gemini service.
- **Video editing:** the editor has a multi-track project interface, project save/restore, media import, AI edit plans, subtitle support, and FFmpeg rendering. Render jobs are persisted and scoped to their owner. FFmpeg/FFprobe availability is checked.
- **Creator and seller operations:** brand profiles, products, campaigns, creator opt-in profiles, creator discovery, collaboration records, and offer status updates have API and database support.
- **Automation foundations:** reminder schedules, notifications, approval queue, per-platform rule settings, Autopilot settings, and execution history are persisted. The reminder scheduler is real.
- **Social connections:** YouTube, Instagram, Facebook, and LinkedIn OAuth adapter structures exist. OAuth state is single-use and time-limited; YouTube uses PKCE; stored tokens are encrypted when the encryption key is configured. Account summaries are available for some providers.
- **Publishing:** approved LinkedIn drafts can be published or scheduled through the LinkedIn API. Other platforms do not have equivalent publishing in this codebase.
- **Voice:** browser speech recognition and speech synthesis are used where available. Voice commands can request a small set of creator or seller actions, all behind a confirmation control.
- **Persistence and deployment:** SQLAlchemy supports SQLite and PostgreSQL URLs; optional MongoDB mirroring and hydration are implemented. Vercel frontend and Render backend configuration are documented.

## Partial features and gaps

- **Central AI agent:** current assistant is a chat/command endpoint plus a small fixed action set. It does not build multi-step plans, use a general tool registry, keep conversation memory, retry tasks, verify external outcomes, or provide a unified task history for every action.
- **Video job reliability:** FFmpeg renders run as FastAPI `BackgroundTasks`, which are tied to the API process. Jobs are stored, but there is no durable queue, independent worker, cancellation endpoint, or real progress reporting. Startup currently marks interrupted jobs failed. This is a restart and scale-out risk for long renders.
- **Social management:** account linking exists, but comment/DM reads, replies, provider webhooks, and most publishing are absent. Automation rules are configuration records; they are not wired to incoming social events. The launch checklist and Meta setup guide correctly call out provider review and permission limits.
- **Publishing workflows:** only LinkedIn publishing and scheduling are implemented. The reminder scheduler does not publish to Instagram, Facebook, YouTube, or TikTok.
- **Voice actions:** the server supports pausing Autopilot, setting a mode, making a draft, creating a campaign, and generating brand ideas. These are fixed actions, not general delegation. The browser speech APIs vary by browser and do not support a managed interruptible voice session.
- **Brand/customer operations:** product data and discovery are present, but no customer inbox, accurate product-enquiry response loop, campaign analytics ingestion, or event-driven customer support automation was found.
- **Collaboration at initial audit:** records and status updates existed without a connected message intake, in-app collaboration alerts, or automated negotiation. The app now creates private in-app alerts for collaboration invitations and decisions; external message intake, email/push delivery, and automated negotiation remain absent.
- **Database changes:** schema creation and additive startup column checks are used; there is no versioned migration directory/tooling visible in the repository.
- **Reliability/security at initial audit:** API-wide rate limiting and deployment checks were missing. The current implementation adds shared database-backed request limits; production load, proxy behavior, and deployment checks still need verification. The social encryption key is required for secure token storage. No error-monitoring integration was found.

## UI-only or misleading states

- The automation screens let users define comment/DM-style rules, but no webhook/event consumer currently executes those rules. The UI should continue to disclose that those platform actions are unavailable until integrations exist.
- The editor's render controls connect to actual FFmpeg processing when FFmpeg is installed; rendering availability depends on the server binary. The editor is more than a mockup, but long-job durability and progress are not production-grade yet.
- Social account pages can show linked-account information, but a linked account does not mean message or comment permissions are available.

## Test and verification status

- The repository contains backend tests for auth, role isolation, AI, media, video, automation, connections, analytics, brand rules, and voice actions.
- WindowsApps `python.exe`/`py.exe` aliases were blocked, but the installed interpreter at `C:\Users\user\AppData\Local\Python\bin\python.exe` works when called directly. FastAPI `TestClient` also needs local Windows socket-pair access; backend tests were run with that access enabled. No external API calls were made; AI calls are mocked in tests.
- Phase 1 focused agent, voice, and Clerk-authentication tests: **23 passed**. The broader authorization selection also includes `test_collaboration_ownership_and_access_control`, which still fails with the pre-existing onboarding-precondition mismatch noted below.
- Latest full backend suite: **95 passed, 2 failed**. The same two failures reported before Phase 1 remain: `test_brand_profile_and_creator_discovery` expects 200 but gets 422, and `test_collaboration_ownership_and_access_control` expects 400 but gets 403. These are unrelated to the agent changes and were left untouched.
- Python AST checks, JavaScript syntax checks, PostgreSQL-dialect DDL compilation for all six agent tables, and `git diff --check` passed. Browser visual testing and PostgreSQL runtime testing have not been done.
- The suite reports two dependency deprecation warnings (AnyIO/Pytest and Starlette/httpx).

## First implementation from this audit

Gemini now supplies only the conversational voice reply. The server's deterministic command parser selects any confirmable action and its parameters. This prevents model-generated action names or parameters from becoming executable proposals. A regression test covers an injected model response that attempts to propose an Autopilot change.

## Phase 1 central agent implementation

- Added Clerk-authenticated agent routes for role-scoped tool discovery, conversation history, new plans, approvals, cancellation, and user-approved preferences.
- Gemini plans from a server-owned tool registry. Unknown tool names, cross-role tools, invalid arguments, and plans above six steps are refused before task records are created. Gemini cannot call arbitrary code or directly execute a tool.
- Added a creator tool that saves a content draft in `pending_approval`, and a seller tool that saves a campaign record after checking the seller's own completed business profile. Neither tool publishes, sends messages, invites creators, or commits money.
- Plans are persisted with messages, understood intent, clarification, ordered steps, status, results, errors, and audit events. Steps run in order; later steps stay blocked until the prior step succeeds and each step is explicitly approved. A declined or cancelled plan performs no pending actions.
- Tool arguments are validated again on execution. The server verifies saved draft/campaign ownership and status before reporting completion. Failure status and audit events are recorded without a success result.
- Approval, rejection, and cancellation now claim the plan row before changing task rows. Concurrent decisions serialize on the same database row; approvals also verify earlier steps are complete. The local tool write, task result, audit event, and final plan state commit together.
- Common credential-like text (password/token/API-key assignments, bearer tokens, JWTs, common provider key prefixes, and PEM private-key blocks) is redacted before conversation storage, Gemini planning, preference storage, plan result storage, and response serialization.
- Added explicitly saved, editable, removable preferences. Only the signed-in user's approved preferences and recent messages are included in that user's role context. The workspace discloses that planning and saved preferences are sent to Gemini.
- Added the premium warm-theme AI Workspace to both creator and seller navigation. It displays conversations, plans, arguments, approval controls, progress, verified results, errors, preferences, and the current role's available tools.
- New tables are additive and created by the existing SQLAlchemy startup `create_all` path; no columns in existing tables were changed. MongoDB mirroring/restoration includes the new records.
- The message contract accepts text or already-transcribed speech and returns text. This keeps planning modality-neutral, but speech recognition and speech output are not implemented in this workspace; availability is reported as false.

### Phase 1 boundaries and limitations

- The initial registry has local database tools only. Broader tools need explicit schemas, role/policy checks, approval treatment, verification, and tests before they are added.
- Gemini must be configured for new planning requests; without it the API returns an honest 503 and does not create a pretend plan.
- Planner output is a proposal and can be wrong. The user reviews each argument set before it is run; external publishing, messages, negotiations, and commitments are outside this phase.
- Tool execution is synchronous and database-local. There is no general background task queue, automatic retry, or speech provider in this phase.
- Preferences are user-provided and sent to Gemini with future planning requests, as disclosed in the workspace.
- Credential redaction uses common formats and is a safeguard, not a guarantee that every secret format will be detected. Users should not paste credentials into conversations or preferences.
- The feature has automated backend tests; browser-level visual testing and PostgreSQL deployment testing remain outstanding.

## Phase 2 video editor review and implementation

- Reused the existing creator-only media library, signed media links, FFprobe metadata, Gemini edit planner and subtitle transcription, saved timeline projects, undo/redo timeline, preview, and FFmpeg render path.
- Added strict typed render inputs, including bounded timing/volume/position values, a safe text color format, and rejection of unknown arguments. The server rechecks each track's media kind and ownership before FFmpeg execution.
- AI edit planning now rejects missing or foreign media IDs, filters main/overlay clips to videos and images, and only allows audio tracks from audio files. Malformed numeric model output is bounded and sanitized.
- Added 4:5 export support alongside 9:16, 16:9, 1:1 and custom dimensions.
- Render settings are stored with each queued job. The scheduler runs a database-backed worker that atomically claims queued and due retry jobs, resumes work after restart, and avoids duplicate processing. FFmpeg outputs must be non-empty and, when FFprobe is available, must probe as playable video before success is recorded.
- Added a creator-only `create_video_project` tool to the central agent. It sees only the current creator's video/image catalog; the tool checks media ownership and kind again at approved execution and saves a 4:5-capable editable project. It does not render or publish.
- Focused Phase 2 tests cover tool approval and media isolation, strict render validation, track-kind checks, 4:5, persisted worker one-shot handling, render failure status, AI plan typing, and subtitle generation.
- Phase 2 focused backend tests: **28 passed**. Latest full backend suite: **102 passed, 2 failed**. The two failures are the unchanged brand-profile payload test (422 instead of 200) and collaboration test onboarding-precondition mismatch (403 instead of expected 400).
- A local synthetic clip rendered through the actual installed FFmpeg and passed actual FFprobe verification at **1080x1350, 2.0 seconds**. Python AST checks and the video editor JavaScript syntax check passed.

### Phase 2 boundaries and limitations

- Gemini receives user instructions, FFprobe/media-library metadata and, when both binaries and duration metadata are available, up to three downscaled sampled frames from each of the three most recent videos. FFmpeg selects likely scene cuts in bounded chunks (first ten minutes at most); if there are no cuts, it samples representative points. Highlight selection is based on those samples, not continuous scene understanding; actions still need user review.
- Gemini-powered edit planning and transcription require the server's `GEMINI_API_KEY`; FFmpeg and FFprobe must be installed on the server. No additional paid service is required by this implementation. Signed media access also needs the existing `TOKEN_ENCRYPTION_KEY` configuration.
- The API exposes FFmpeg-reported progress, owner-scoped cancellation, and bounded exponential retry for temporary process/resource failures. Invalid input and render/filter failures are not retried. Startup recovery schedules interrupted jobs within the remaining retry budget. The worker is still hosted by the API scheduler rather than a separately supervised durable queue, so a process crash can delay work until restart and multi-instance coordination is not established.
- External publishing, social APIs, and external actions remain outside this phase.

## Phase 3 social integrations and Gemini verification

- Added TikTok's official Login Kit and Display API as a read-only provider adapter. OAuth state is reused from the owner-bound connection flow, callback URLs must be HTTPS, refresh-token rotation is encrypted, and profile/video listing supports cursor pagination. TikTok publishing is not implemented.
- Existing Instagram, Facebook, YouTube, and LinkedIn adapters retain their existing provider boundaries. Read-only provider calls use bounded retry, page cursors where supported, and account-scoped cached content snapshots. Social summaries expose configured/connected state, granted scope text when returned, sync errors and honest feature limitations; secrets remain server-side.
- Cached social content is scoped by user and connection, de-duplicated by provider item ID, and removed on disconnect. Missing provider metrics are not replaced with zero. Only LinkedIn's pre-existing approval-gated member publishing remains available.
- Gemini content-generation requests were reviewed against the configured REST endpoint/model and made stricter about malformed responses and provider errors. A real minimal request using local configuration returned HTTP 400 `INVALID_ARGUMENT` with Google's sanitized response that the API key is not valid. The key value was not logged or documented. This confirms the local configured key is invalid; production Render configuration could not be inspected and was not changed.
- Focused social and Gemini tests use mocked providers; no live social account or provider OAuth flow was used. The actual Gemini diagnostic above is the only external provider request made for this Phase 3 review.
- Setup requirements and platform limits are documented in `social_integrations_setup.md`. Production app review, credentials, scopes, callbacks, and user consent remain provider-console tasks. Facebook Page selection/insights/publishing, Instagram publishing/messaging, YouTube Analytics reports/uploads, TikTok publishing, and social webhooks remain unavailable.

## Phase 6 reliability fixes in the complete project pass

- The shared frontend API module exports `put`; Automation's Autopilot update calls match the backend's `PUT` routes. This was verified by importing the module and checking its exported methods.
- Reminder schedules now use a database compare-and-set claim for each local due date so separate API workers cannot create duplicate reminders for a plan.
- Video workers persist a heartbeat while FFmpeg reports progress. Startup and queue polling recover only stale leases after a ten-minute threshold, and the conditional update rechecks staleness so a live worker heartbeat wins. Reminder auto-preparation marks its render as processing before calling the synchronous renderer, preventing the general queue poller from claiming the same job.
- LinkedIn publishing atomically claims approved drafts. A replay of an already published draft returns its saved result. Network failures or provider 5xx responses after submission are recorded as an uncertain outcome and require a manual LinkedIn check before retry; the app does not automatically submit again.
- The full backend suite passes locally. No PostgreSQL server, provider account, or production deployment access was available, so those runtime checks remain separate from the local test evidence.

## Seven-phase readiness snapshot (2026-12-02)

| Phase | Local implementation status | Remaining limits |
|---|---|---|
| 1. Central AI Agent | Existing server-owned tools, role checks, approvals, sequential plans, saved preferences and history are present and covered by backend tests. Failed local actions can be retried up to three times, with a fresh approval required for each retry. | Gemini generation is currently blocked by the invalid local API key reported by Google's actual response. Production key status is not visible from this workspace. |
| 2. Video editor | Existing upload, owner-scoped projects, FFmpeg rendering, persisted jobs, progress/cancel/retry paths and output verification are present; a separate worker entry point is available. | The worker still needs a supervisor, a shared persistent media volume, and staging validation against PostgreSQL. |
| 3. Social integrations | Official provider adapters and account summaries exist; TikTok read-only Login Kit/Display API was added, plus bounded pagination, cached sync data, expiry/errors and UI capability disclosure. | Meta, TikTok and LinkedIn credential pairs are absent in this local configuration. Google settings exist, but no live channel authorization was performed. Provider permission review and publishing APIs not in code remain required. |
| 4. Creator/brand collaboration | Seller onboarding, campaigns, opted-in creator discovery, verified/unverified metrics, matching reasons, invitations, campaign discovery/application, seller review, creator withdrawal, role-limited status transitions and private in-app notifications are implemented. Metrics and campaign ownership are checked server-side. | Payment processing, verified earnings and email/push notification delivery are not implemented. |
| 5. Content creation and management | Gemini drafts, creator preferences, versioned editable drafts, approval queue, reminder plans and available platform publishing hooks exist. | Gemini key currently blocks generation; broad scheduled publishing is not implemented. |
| 6. Automation and voice | Automation API methods match the client, `api.put` exists, reminders have database claims, LinkedIn publishing is approval-gated and duplicate-aware, a standalone scheduler/worker entry point is available, and browser speech APIs support voice input/output where available. | The worker needs deployment under a supervisor with shared persistent media storage; managed streaming voice, social event triggers and broad retry/cancel controls are not implemented. |
| 7. Security and launch | Backend suite and local syntax checks pass; PostgreSQL DDL compiles; additive schema setup, ignored secret files, and shared database-backed API limits are present. | This is not production-launch clearance: no live social OAuth tests, production secret/store inspection, PostgreSQL runtime test, frontend test/build pipeline, load test, or deployment review was possible. Rate-limit concurrency and proxy identity need production-like load validation. |

### Local configuration presence (values never displayed)

The local environment has the Clerk publishable setting, database setting, token-encryption setting, and Google OAuth client pair. Meta, TikTok, LinkedIn, and MongoDB settings are absent. `API_PUBLIC_URL` and `FRONTEND_ORIGIN` are HTTP local-development addresses. A real text-only request through CreatorOS's Gemini service returned a sanitized invalid-key error for the locally configured `GEMINI_API_KEY`. Production settings were not read or changed.

### Launch decision

The project is suitable for continued local development and test work. Do not treat it as production-ready until the server owner verifies/replaces the Gemini key through the secret manager, configures HTTPS frontend/API origins and provider credentials/approved scopes, performs live OAuth and publishing checks for only the permissions actually granted, and tests PostgreSQL plus worker operation in staging. No production account, key, database, or deployment was modified during this review.

### Phase 2.1 production readiness verification

- FFmpeg's machine-readable progress channel is persisted to each job; unknown duration is represented without invented percentages, and completion is reported only after output verification. The editor displays progress and current attempt state and offers cancellation for queued or running work.
- Cancellation is scoped to the authenticated owner. Queued/retry-wait jobs are marked cancelled atomically; active FFmpeg processes are terminated and cannot transition to success after a cancellation request.
- Retry count is bounded (default two retries, configurable from zero through five). Only temporary process/resource failures retry with exponential delay; permanent media/render errors fail directly. Attempt count and next retry time are exposed on the job.
- Scene-aware analysis uses FFmpeg scene-cut timestamps, extracts at most three small frames from each of three recent videos, and sends those samples with their real media IDs/timestamps to Gemini. Gemini suggestions are restricted to provided samples and validated media IDs. This is sampled visual assistance, not full-video semantic understanding.
- Historical Phase 2.1 verification reported 35 focused tests passed and 109 passed / 2 failed in the full suite (brand-profile payload and collaboration precondition expectations). The latest full-suite rerun below now passes all tests.
- Local synthetic scene-cut verification passed: FFmpeg identified the cut at **1.0s**, generated a representative JPEG sample, a real render reported **90%** machine progress, and FFprobe verified the output as playable video. No Gemini API call was made.
- Python 3.14.6 is available at `C:\Users\user\AppData\Local\Python\bin\python.exe`; the Windows Store `python.exe` alias fails to launch. The complete test run required localhost socket access for Starlette TestClient. No system settings or interpreter installation were changed.
- A PostgreSQL DDL check found and fixed a missing explicit integer type on `output_media_id`. The additive column upgrader now translates SQLite-style `DATETIME` and boolean defaults for PostgreSQL; regression checks cover generated video-job DDL and the type conversion. PostgreSQL service testing is **blocked**: `psql` was not available and the environment's configured database is SQLite, so there was no live migration or integration run. Browser testing is **blocked** because the available desktop automation Node kernel could not initialize (missing kernel asset path); no authenticated browser session was inspected.

### Phase 2.1 remaining limitations

- `python -m app.worker` runs reminders and video queue polling outside the API process. Run it under a process supervisor and give it the same database and persistent media volume as the API. Atomic database claims coordinate multiple pollers, but PostgreSQL and production-load behavior still need staging verification.
- Live PostgreSQL migration/integration and authenticated browser verification remain outstanding. The current schema upgrade path adds columns at startup; it is not a versioned migration system.
- Gemini scene interpretation requires `GEMINI_API_KEY` and transmits selected JPEG samples plus the user's instruction to Gemini. Frame sampling is limited to the first ten minutes per video and does not guarantee that every useful moment is found.

### Latest reliability and verification update (2026-12-02)

- Fixed a duplicate-render race for reminder auto-preparation: it now claims the job as processing before commit, so the global queue worker cannot claim the same job.
- Startup and queue recovery now use worker heartbeats and recover only stale processing leases. A regression test confirms that an old job with a current heartbeat stays active while stale jobs are recovered.
- Agent approval handling now re-reads task state after a commit acknowledgement error. If the database committed the tool result but the acknowledgment failed, the task remains reported as completed instead of being overwritten to failed. A regression test verifies one saved draft and a completed task in this case.
- Failed agent actions can be manually retried up to three times. Each retry is tenant-scoped, audited, requires fresh approval, and never executes from the retry endpoint. The retry counter is added through the existing additive schema upgrader and has a PostgreSQL DDL regression check.
- Content draft edits preserve the prior title, caption, hashtags, and link in an owner-scoped revision table. Owners can list and restore revisions while a draft is pending; restore preserves the current version first.
- Collaboration transitions now enforce participant roles and valid status changes. Invitation, creator response, and completion events create owner-scoped in-app notifications; sellers can view and mark their own notifications read.
- Creators can browse active campaigns and apply using opt-in metrics. Sellers can accept or decline applications; creators can withdraw pending applications. Duplicate active campaign records are rejected, campaign links are ownership-checked, and invite identity/metrics are derived from the creator account rather than client input.
- Collaboration records retain a `Verified`, `Unverified`, or `Not available` metrics label using a non-destructive startup column addition, so metric provenance remains visible during application review.
- Added a standalone worker command (`python -m app.worker`) for deployments that keep long-running reminders and video queue processing outside API instances. API schedulers can be disabled with `SCHEDULER_ENABLED=false`; both processes must share the database and media storage.
- API requests now use atomic fixed-window database buckets: 300 requests per minute per caller for general endpoints, 30 per minute for AI-heavy endpoints, and 10 authenticated Gemini requests per minute per database user. Scheduled AI draft preparation uses the same user allowance. Bucket keys store only digests; raw client addresses and authorization tokens are not stored. Old buckets are cleaned after two days. SQLite and PostgreSQL use their native upsert operations.
- Focused recovery/reminder tests: **5 passed**; focused retry/failure tests: **2 passed**; focused draft history tests: **2 passed**; focused collaboration/auth tests: **5 passed**; rate-limit tests: **4 passed**; standalone worker lifecycle test: **1 passed**; focused commit-acknowledgement test: **1 passed**. Full backend suite after all fixes: **127 passed**, with two dependency deprecation warnings and no failures.
- Python syntax/AST checks (**75 files**), frontend JavaScript syntax checks (**27 files**), PostgreSQL DDL compilation (**27 tables**), and `git diff --check` passed in the current verification pass. The frontend has no configured automated test/build script. PostgreSQL runtime, provider OAuth, production configuration, and deployment checks remain unavailable, so the project is not production-ready.
- Campaign application regression coverage now includes opt-in enforcement, metrics thresholds, duplicate prevention, seller tenant isolation, valid accept/decline transitions, creator withdrawal and metrics provenance. The latest full backend suite is **128 passed**, with two dependency deprecation warnings and no failures.

## Recommended implementation order

1. Add durable, one-time action proposals and a unified execution log for the existing assistant actions.
2. Deploy the standalone worker under supervision with shared persistent media storage, then validate multi-instance queue behavior against PostgreSQL in staging.
3. Add versioned database migrations and production monitoring, then load-test the request limits and run the suite against PostgreSQL and supported provider test accounts.
