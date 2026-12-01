# Social integrations setup and current limits

CreatorOS keeps provider credentials and encrypted user authorization data on the backend. Configure values only in the server's secret store; never add real credentials to this file, the frontend, or source control.

## Server configuration

- All OAuth providers need `API_PUBLIC_URL` set to the publicly reachable HTTPS API origin and the exact callback registered with that provider: `/api/connections/{platform}/callback`.
- The existing social-token encryption setting must be configured (`TOKEN_ENCRYPTION_KEY`). Without it, linking is disabled rather than storing plain tokens.
- TikTok uses `TIKTOK_CLIENT_KEY` and `TIKTOK_CLIENT_SECRET`. The registered callback must use HTTPS. Its read-only Login Kit/Display API integration requests `user.info.basic` and `video.list`; TikTok must approve those scopes for the app and each account holder must consent.
- Instagram uses the existing Meta app credentials and `INSTAGRAM_LOGIN_CONFIG_ID` (or the existing Facebook app credential fallback). Only the professional account information and media exposed by the selected Meta Login for Business configuration are available.
- Facebook uses the existing Meta app credentials. The current integration reads a basic profile and discovers Pages exposed to the account. It does not store selected Page authorization, read Page posts/insights, or publish as a Page.
- YouTube uses the existing Google OAuth client settings and requests read-only YouTube Data and Analytics scopes. The current workspace uses channel/video data and statistics returned by the Data API; it does not call Analytics reports or upload videos.
- LinkedIn uses the existing LinkedIn OAuth settings. The existing approval queue can publish approved member posts if the app has the required permission. Company-page management/analytics are not implemented.

The sample environment file lists setting names only. Do not paste credentials into chat, documentation, tests, or logs. Provider review, redirect registration, production secret configuration, and consent screens must be completed in the relevant provider consoles by an authorized project owner.

## Data and reliability behavior

The backend stores OAuth access and refresh credentials encrypted and never returns them to the browser. Social connection and cached-content reads are scoped to the signed-in creator. Provider overviews save bounded pages by provider item ID, preserve metrics that are actually returned, and record last successful sync/error status. Missing metrics remain unavailable. Read requests use bounded retries; OAuth, publish, and revoke requests are not automatically retried.

Disconnect removes the local connection and cached content and makes a best-effort provider revocation request. OAuth state is short-lived, single-use, and tied to the platform and initiating user. Configure the production callback URLs and HTTPS origin exactly; no live provider connection is implied by a configured app credential.

## Gemini diagnosis

The configured local Gemini API key was tested with a minimal text-only `generateContent` request. Google returned HTTP 400 `INVALID_ARGUMENT` with the sanitized message that the key is not valid. The implementation now reports this as a configuration error and safely handles malformed provider responses. No secret value is recorded here. The configured model name and API endpoint were not the cause indicated by that response. The production Render environment could not be inspected from this workspace, so its `GEMINI_API_KEY` still needs to be checked by an authorized operator in Render without sharing the value. No external secret was changed.

## Not implemented in this phase

Instagram/Facebook publishing and messaging, Facebook Page selection and Page insights, YouTube uploads and Analytics reports, TikTok posting, provider webhook ingestion, and cross-platform analytics are not available. TikTok Display API access depends on app scope approval. No unofficial API or scraping is used.
