# CreatorOS (complete project, everything in one folder)

A workspace for content creators and product sellers to manage social media work.
Built so far: website pages, Clerk sign-up and sign-in, creator and seller roles, daily upload reminders, notifications and an approval queue.
Not built yet: social connections, publishing, video editing, analytics.

## Quick start on Windows

1. Install Python 3.12 or newer from python.org (tick "Add python.exe to PATH").
2. Double click install.bat (one time only). It installs the packages and creates your .env file.
3. Set up sign-in with Clerk: follow documentation/clerk_setup.md and paste your key into .env.
4. If you used an older version, delete backend\creatoros.db once (the database layout changed).
5. Double click start-backend.bat and leave that window open.
6. Double click start-frontend.bat and leave that window open.
7. Open http://localhost:5500

Sign-up and sign-in only work after step 3. Without a Clerk key the pages say so instead of pretending.

API documentation: http://localhost:8000/docs     Backend tests: cd backend, then py -m pytest

## Folders

- frontend/       the website (HTML, CSS, JavaScript)
- backend/        the API (FastAPI): app/ and tests/
- tools/          the local website server
- documentation/  design rules, launch checklist
