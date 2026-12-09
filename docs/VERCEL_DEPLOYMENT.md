# Vercel public deployment

December 10, 2026. Public URL: https://markinit.vercel.app

- Base implementation: local shock/quality checkpoint `71e3480`.
- Vercel Hobby with FastAPI and compiled React assets; isolated Neon free PostgreSQL database, Singapore database region. No account credentials, data snapshots, or database exports are included.
- PostgreSQL adapter preserves journal, evidence, forecast, graph, paper mark, and inference reservation tables. The local SQLite route remains available. Cloud executions finish before the POST returns. A database lease bounds the deployment to one research writer at a time; separate instances share rate admission and the reservation ledger.
- Python runtime is pinned to 3.12. Runtime dependencies are specified in pyproject.toml and requirements.txt. The first build returned HTTP 500; declaring project dependencies and including application assets corrected it.
- Verified production HTTP 200 for the homepage, health API, company list and JavaScript bundle. TCS research POST returned 202; a separate status GET returned 200 and a completed result. No credentials printed. All 219 pre-existing tests passed in the deployment copy. Frontend build and configured Ruff checks passed.
- Limitations: live inference and market price feed are not configured. Public evidence is limited by the existing data policy. No full cloud shock, load, or multi-instance contention test has been completed. The endpoint is a working research desk in deterministic mode, not proof of a live-price or AI forecast. Cloud administrative withdrawal is disabled; direct requests are serialized, and the UI waits for the POST to finish before displaying the stored audit. The deployment is CLI-managed and is not automatically synchronized by GitHub pushes.

For a fresh deployment, use the repository root, an isolated authorized PostgreSQL database, and the included Vercel configuration. Never populate public storage with a private research database. Set authorized server inference and market inputs only in the hosting environment.
