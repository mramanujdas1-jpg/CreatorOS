# Clerk setup (sign-up and sign-in)

CreatorOS no longer has its own login. Clerk handles email, phone number (SMS code), username and Google sign-in.
Our API only checks Clerk's session token. We never see or store passwords, codes or Google logins.

## Steps (about 10 minutes)
1. Create a free account at clerk.com and create an application (for example "CreatorOS").
2. In the Clerk dashboard open User & Authentication, then Email, Phone, Username. Turn on what you want people to use:
   Email address, Phone number (SMS code), Username. Choose which ones are required at sign-up.
3. Open Social connections and turn on Google (and Facebook if you want it). In development Clerk provides shared test credentials.
4. Phone sign-in only works for countries on the SMS allowlist. Open the SMS page in the dashboard, Settings tab, and make sure
   India (and any other country you need) is enabled. Check the SMS cost and limits for your plan before launch.
5. Open the API keys page and copy the Publishable key (starts with pk_test_ or pk_live_).
6. Put it in the .env file in the project root:  CLERK_PUBLISHABLE_KEY=pk_test_...   then restart the backend.
7. Delete the old file backend\creatoros.db once (the database layout changed). It only contains test accounts.
8. Open http://localhost:5500/register.html. You should see Clerk's sign-up form in CreatorOS colors.

## Fewer fake accounts
Require a verified phone number or email at sign-up, turn on Clerk's bot protection if your plan offers it (check the
dashboard under attack protection), and restrict SMS to the countries you serve. No system removes fake accounts completely,
so keep rate limits and abuse reports in the plan.

## How the check works
The browser asks Clerk for a short-lived session token and sends it in the Authorization header. The API downloads Clerk's
public keys, verifies the signature, expiry, issuer and the authorized origin, then loads our own user record by the Clerk user id.
Our record holds only a name and the role (creator or seller), chosen once after the first sign-in.

## Before launch
Create a Clerk production instance with your real domain, use the pk_live_ key, and set FRONTEND_ORIGIN to your real site address.
