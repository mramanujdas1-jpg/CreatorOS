# Launch checklist

Nothing launches until every box is checked. "Verified" means the Phase 2 test run checked it in a real browser.

## Done and verified in Phase 2 (re-run the test after every change)

- [x] No horizontal scrolling at 320, 375, 768 and 1280 px (all pages, menu open and closed)
- [x] No broken internal links, anchors, CSS, font or script paths
- [x] Mobile menu on public pages and app pages (opens, closes with Escape, closes on link click)
- [x] Favicon on every page
- [x] Unique page title and meta description (50 to 160 characters) on every page
- [x] Footer links point to real pages
- [x] Custom 404 page (served with status 404 by the dev server)
- [x] Copyright year updates itself
- [x] Logo links to the home page on every page
- [x] Email and phone are clickable links when set in js/config.js, hidden when empty
- [x] Success, error and info messages (toast), plus inline field errors
- [x] No buttons that pretend to work (unavailable buttons are disabled and say so)
- [x] No em dashes, emoji, gradients, pill radii, purple values or made-with badge in the code
- [x] No images yet, so nothing to compress (see "Later")

## Done and verified in Stage 2 (Clerk and first automation)

- [x] Sign-up and sign-in handled by Clerk; the API verifies Clerk's token (signature, expiry, issuer, origin) on every request
- [x] One-time onboarding chooses creator or seller; the role cannot be changed afterwards or set to anything else
- [x] Creator and seller pages guarded in the browser and on the server (verified with a stand-in for Clerk's script)
- [x] Daily or weekly upload reminders: real scheduler, fires once per local day, pause and resume
- [x] Notifications and an approval queue (approve or reject), private to each user

## Done and verified in Stage 3 (social connections)

- [x] Connect and disconnect with a safe sign-in flow: single-use state, PKCE for YouTube, forged, replayed and expired links refused
- [x] Tokens encrypted in the database and never sent to the browser; disconnect revokes the token at Google
- [x] YouTube channel data on the Social accounts page, with hidden or missing numbers shown as "Not available"
- [x] Each user sees only their own connections

## Before launch (not done yet)

- [ ] Test sign-up and sign-in with the real Clerk keys (only a stand-in was tested so far)
- [ ] Clerk script versions are pinned in frontend/js/clerk.js (clerk-js@6, ui@1). If the sign-up form shows "outdated version of Clerk", check Clerk's JavaScript quickstart for the new numbers and update them there
- [ ] Check SMS allowlist, SMS cost and bot protection in the Clerk dashboard
- [ ] Run the backend tests against PostgreSQL (so far only SQLite was tested)
- [ ] Every future API route that returns private data must use current_user or require_role
- [ ] Test the YouTube connection with the real Google client (so far only a pretend Google was tested)
- [ ] Create the Meta app, then test Instagram and Facebook for real (code is written from the documentation only)
- [ ] Add the live redirect addresses in Google Cloud and Meta; Google verification and Meta review before other people connect
- [ ] Back up TOKEN_ENCRYPTION_KEY somewhere safe; use a secrets manager in production
- [ ] Rotate the Google client secret that was shown in a screenshot
- [ ] Use a Clerk production instance and set FRONTEND_ORIGIN to the real site address; serve everything over HTTPS
- [ ] The reminder timer runs inside the API process; run only one API process, or move it to a worker, before scaling
- [ ] Add API rate limiting

- [ ] Set real email and phone in frontend/js/config.js
- [ ] Remove every `.dev-note` element (search the project for dev-note)
- [ ] Update or remove the "Project status" section on the home page
- [ ] Have the privacy policy and terms reviewed by a qualified person, add governing law, make them match what the product really does
- [ ] Buy and connect the custom domain, then confirm HTTPS works
- [ ] Configure the host so unknown addresses show 404.html with status 404 (Vercel does this automatically for a root-level 404.html)
- [ ] Compress every image added later (use WebP or compressed JPEG, set width and height)
- [ ] Replace any remaining demo data, and confirm no fake numbers are shown
- [ ] Final scan of the live site: no made-with badge, no horizontal scroll on a real phone, every link works
