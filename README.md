# CreatorOS (complete project, everything in one folder)

A workspace for creators and product sellers. The existing application includes Clerk sign-in, creator and seller workspaces, a central AI Agent, a video editor and render worker, creator/brand collaboration tools, content approvals, reminder automation, and official social connection adapters.

The repository audit and setup guides describe which functions are live in code, which require provider approval or credentials, and which capabilities are not implemented. A connected social account does not imply that publishing, messaging, or analytics access is available.

## Quick start on Windows

1. Install Python 3.12 or newer from python.org (tick "Add python.exe to PATH").
2. Double-click `install.bat` once to install backend packages and create the local `.env` file.
3. Add only the provider settings you have configured to `.env`; the server reads the names listed in `.env.example`. Setup instructions are in `documentation/clerk_setup.md`, `documentation/meta_setup.md`, and `documentation/social_integrations_setup.md`.
4. Keep existing database files when upgrading. Back up the database before starting a newer version; the current startup path makes additive schema updates.
5. Double-click `start-backend.bat` and leave that window open.
6. Double-click `start-frontend.bat` and leave that window open.
7. Open http://localhost:5500

For a separate background process, open another terminal in `backend` and run `python -m app.worker`. When a separately supervised worker is used in deployment, set `SCHEDULER_ENABLED=false` on API instances and mount the same persistent media directory for both API and worker processes.

Sign-up and sign-in only work after step 3. Without a Clerk key the pages say so instead of pretending.

API documentation: http://localhost:8000/docs     Backend tests: from `backend`, run `python -m pytest`

## Folders

- frontend/       the website (HTML, CSS, JavaScript)
- backend/        the API (FastAPI): app/ and tests/
- tools/          the local website server
- documentation/  design rules, launch checklist
