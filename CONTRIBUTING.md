# Contributing

Thanks for helping. Bug reports, setup fixes and new routes are all welcome.

## Set up

```sh
git clone https://github.com/Anoxxx/personal-agent-api.git
cd personal-agent-api
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

The `dev` extra includes the MCP listener dependencies and the OpenAI SDK used in tests.

## Run the checks

Run these before you open a pull request.

```sh
pytest
ruff check .
ruff format --check .
python -m build
```

Tests use fake or simulated upstreams and temporary databases. They never contact a vendor account.

`tests/test_bridges.py` runs the real dots-bridge and muse-proxy apps with a simulated assistant and device. Each test is skipped unless that bridge is installed. [.github/workflows/ci.yml](.github/workflows/ci.yml) shows the install commands for these optional upstreams.

Do not add tests that need live accounts or real credentials.

## Ground rules

- **Reach the agent the user chose.** A route must deliver the request to the user's existing agent, or to a person in manual mode. Never answer with a base model in its place.
- **Send once.** Never add automatic retries or resends. A delivery that may have reached the agent should end as `delivery_unknown`, or `waiting` for push routes.
- **Respect provider terms.** A new route must work within the provider's terms. Link the terms in the setup guide.
- **Keep secrets out.** No keys, tokens, personal data or real prompts in code, tests, logs, issues or screenshots.
- **Keep it small.** Prefer a short adapter and a clear setup section to a framework.

## Add or change a route

1. Find the provider's official API, or a maintained bridge. Pin the bridge to a commit in the docs.
2. Add the adapter and tests with a fake or simulated upstream.
3. Update the table in `README.md` and the section in `docs/setup.md`.
4. List the sources you checked in your pull request. Say whether anything was tried with a live account.

Many agents need no code at all. A custom entry in `agents.toml` can connect an OpenAI-compatible endpoint, an MCP inbox or a webhook.

## Update the catalog

`src/personal_agent_api/catalog.json` mirrors the [PersonalAgentEval leaderboard](https://personalagenteval.com/leaderboard/). When the leaderboard changes, update the file and its `as_of` date, and check the README table in the same pull request.

## Docs style

Write short sentences in plain English. Put the action first. Use one idea per bullet. Make no claim you have not checked.

## Pull requests

- One topic per pull request.
- Describe what changed and how you verified it.
- By contributing, you agree that your work is released under the [MIT License](LICENSE).
