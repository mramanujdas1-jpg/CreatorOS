# Google Veo 3.1 video generation

CreatorOS has an opt-in Veo generation path inside the existing AI Video Editor. It calls the Google Cloud Gemini Enterprise Agent Platform REST API from the backend. Veo output is separate from Gemini edit planning, Gemini video/scene analysis, and Hey OS's Groq speech-transcript planning.

## Server configuration

Set these values only in the backend's secret environment configuration:

- `GOOGLE_CLOUD_PROJECT_ID`: Google Cloud project ID with the Agent Platform API enabled and Veo access/quota provisioned.
- `GOOGLE_CLOUD_SERVICE_ACCOUNT_JSON`: the server-side service-account JSON used for OAuth access tokens. Grant only the Google Cloud permissions needed to invoke the Veo model. Never put this JSON in frontend settings or source control.
- `GOOGLE_CLOUD_LOCATION`: optional; this integration currently accepts `us-central1` only.

The app remains unavailable for Veo generation until project ID and service-account JSON are configured. The app does not use the Gemini API key for video generation, and does not fall back to Gemini.

## Behavior and safety

- Supported models: `veo-3.1-fast-generate-001` and `veo-3.1-generate-001`.
- The editor accepts text prompts, or an owned JPEG/PNG image from the Media Library (20 MB maximum). Image-to-video is limited to eight seconds in this interface.
- The editor supports 9:16 and 16:9, durations 4/6/8 seconds for text prompts, one output per request, and resolutions supported by the selected model.
- Before a request is queued, the editor shows Google's published one-output audio-enabled list-price estimate and asks the user to confirm. Actual project billing, quota and availability are controlled by Google Cloud.
- The generation worker sends one provider submission per job. It never automatically repeats a paid submission. If submission times out before Google returns an operation name, the job is marked `submission_unknown`; another generation is blocked until that uncertain job is resolved.
- Accepted operations are polled as read-only status checks. Cancellation is available only before submission; this integration does not claim provider-side cancellation.
- A completed response must include video bytes that pass MP4 container validation (and FFprobe validation when FFprobe is installed) before the job is reported as successful and added to the owner's Media Library.
- The result uses the existing `MEDIA_DIR` file storage. Production deployment must provide durable storage to the API and background worker that process CreatorOS media. The current application does not copy output to object storage.
- A new `veo_generation_jobs` SQL table is created with the existing non-destructive SQLAlchemy startup table creation. There are no edits or destructive migration steps for existing tables.

## Deployment prerequisites and limitations

Before enabling this feature in Render, configure the three environment values above in the backend service, provision Veo model access/quota in the chosen Google Cloud project, and ensure the backend and worker share a durable `MEDIA_DIR`. Verify the configured project's billing method and price before enabling paid generation. This implementation has not made a live Veo request; credentials, quota, project access, API behavior and deployed storage must be verified in an approved environment before production use.

Vercel serves the existing static frontend and requires no Google Cloud credentials. The background worker must run the scheduler with `SCHEDULER_ENABLED=true`; if the API service itself runs that scheduler, avoid running a second worker unless both processes share the same media storage. Existing Veo progress is provider job state, not an invented percentage.
