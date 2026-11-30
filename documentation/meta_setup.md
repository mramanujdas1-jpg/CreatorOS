# Instagram and Facebook setup (Meta developer app)

Status: the code is written from Meta's documentation and tested only with simulated Meta responses.
It has NOT been tested with a real Meta app yet. Expect to fix small details during your first real test.
Menu names in the Meta dashboard change often. If a name below does not match, look for the closest one.

## What you need
- A Facebook account and a Meta developer account (developers.facebook.com).
- For Instagram: an Instagram **Business or Creator** (professional) account. Personal accounts cannot connect.

## Steps
1. Create an app at developers.facebook.com (type: Business). Name it CreatorOS.
2. Add the product **Instagram** and choose **API setup with Instagram login**.
   In "Set up Instagram business login" open "Business login settings":
   - Add this OAuth redirect URI: `http://localhost:8000/api/connections/instagram/callback`
   - Copy the **Instagram App ID** and **Instagram App secret** (they are different from the main Meta App ID).
   - Put them in `.env` as INSTAGRAM_APP_ID and INSTAGRAM_APP_SECRET.
3. Add the product **Facebook Login** (for web). In its Settings add the Valid OAuth Redirect URI:
   `http://localhost:8000/api/connections/facebook/callback`
   Then open Settings, Basic: copy the **App ID** and **App secret** into `.env` as FACEBOOK_APP_ID and FACEBOOK_APP_SECRET.
4. While the app is in **Development mode**, only people with a role on the app can connect. Add your Instagram account as an
   Instagram tester (App roles, Roles) and accept the invitation inside Instagram (Settings, Apps and websites, Tester invites).
5. Restart the backend. On the Social accounts page the Instagram and Facebook rows should now offer a Connect button.

## If Meta refuses an http://localhost redirect address
Use an https tunnel (for example ngrok or Cloudflare Tunnel) pointing at port 8000. Put the https address in `.env` as
`API_PUBLIC_URL=https://your-tunnel-address` and register `https://your-tunnel-address/api/connections/instagram/callback`
(and the facebook one) in the Meta dashboard.

## Before other people can connect (go live)
- Meta app review and Business Verification are needed for permissions beyond your own test accounts, and can take weeks. Start early.
- Meta requires a privacy policy URL and a way for people to delete their data (Settings, Basic). Our privacy page is only a draft.
- Add the live redirect addresses next to the localhost ones, and switch the app to Live mode.

## Limits to know
- Disconnect deletes our saved access. Instagram offers no simple revoke call, so the person can also remove CreatorOS under
  Instagram Settings, Apps and websites. Facebook disconnect does revoke the permissions at Facebook.
- Instagram tokens last 60 days and renew while valid; Facebook long-lived tokens cannot renew silently, so the person must reconnect when they expire.
- Reading comments, messages or publishing needs more permissions and Meta approval. Not built yet.
