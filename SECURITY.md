# Security

Personal Agent API lets programs send requests to agents that act with your accounts. Treat every key in `.env` like a password to those accounts.

## Report a vulnerability

Report privately through GitHub. Open the repository's **Security** tab and choose **Report a vulnerability**. If that option is missing, open an issue asking for a private contact, and leave out any details.

Include the version, the affected route and steps to reproduce. Leave real keys and personal data out of reports.

## What the gateway does

- Listens on `127.0.0.1` only, for the main API and every MCP listener.
- Requires `PAA_API_KEY`, at least 32 characters, on every route except `/health`.
- Gives each MCP listener its own key of at least 32 characters.
- Refuses to start if `PAA_API_KEY` and the MCP keys match each other or any upstream key. Upstream keys are not compared with each other.
- Limits each MCP key to its own agent. A pull key can claim and answer that agent's jobs. A push key can only answer them. No MCP key can create jobs or call the main API.
- Accepts upstream URLs only over HTTPS, or plain HTTP on loopback, and without embedded credentials.
- On POSIX systems such as macOS and Linux, creates `.env` and the job database for your user only, and refuses a job database that others can read. On other systems, protect these files yourself.
- Keeps upstream response bodies, URLs and credentials out of job errors.
- Never retries or resends a job, including after a restart.
- Turns on only the routes you configure. Out of the box, only the offline demo runs.

## What it cannot protect

- **Your agent's power.** Anyone with `PAA_API_KEY` can ask your agent to act with your email, calendar, files or payments. Your agent's own approval rules are the last check. See [Keep your approvals](docs/setup.md#keep-your-approvals).
- **Repeated actions.** The gateway attempts delivery at most once per job. An agent, bridge, provider or caller can still repeat an action. Check a job by ID before you send it again.
- **Prompt injection.** Agents read email, web pages and documents. Text in those sources can try to steer them. Provider safeguards help, and none of them is perfect.
- **Stored data.** Prompts and replies sit in plain text in `.paa/jobs.sqlite3` until `PAA_RETENTION_SECONDS` passes. Disk encryption and backups are up to you.
- **Exposed listeners.** Providers must reach MCP listeners over HTTPS. Use a tunnel or reverse proxy that you control, expose only that listener's port, and never expose port 8787.
- **Upstream credentials.** Some upstream keys carry full owner access. The OpenClaw gateway token is one example. Keep those services on loopback or a private network.
- **Bridges, proxies and providers.** muse-proxy and dots-bridge are unofficial third-party projects. Any OAuth proxy you add for Gemini is your own choice. Review each one before you run it. Providers can change, limit or revoke access at any time.
- **Manual notes.** A manual reply is whatever the operator types. The gateway cannot check it.
- **Terms.** Some providers restrict automation or allow only personal, non-commercial use. You are responsible for following each provider's terms.

## Good practice

- Generate each key with `python -c 'import secrets; print(secrets.token_urlsafe(32))'`.
- Keep `.env`, `agents.toml` and `.paa/` out of version control.
- Rotate a key at the provider and in `.env` as soon as you suspect a leak, then restart.
- Stop listeners, tunnels and routines you no longer use.
- Try new routines with harmless prompts before you rely on them.
