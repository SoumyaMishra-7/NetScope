# NetScope X — Network Observability & Cloud Reliability

NetScope X monitors explicitly authorized public web services, diagnoses DNS/TCP/HTTP/TLS issues, records real check history and incidents, and analyzes uploaded logs and Ethernet PCAP files. This branch replaces the dashboard's synthetic telemetry with actual measurements.

## Capabilities

- Operator login (signed, expiring JWT; no demo authentication).
- Up to 50 configured monitors; intervals 5 minutes to 24 hours.
- Scheduled checks using Celery Beat, Redis and an independent worker; PostgreSQL-backed scheduling leases prevent duplicate concurrent runs.
- Manual wake/check request, bounded three-attempt readiness observation, five-minute cooldown and observed recovery duration evidence. This is an HTTP availability request, not a provider control-plane wake command; suspected cold starts are heuristic, not verified sleep status. Respect hosting-provider policies.
- DNS resolution, pinned public-address TCP/TLS connection, HTTP response status, latency and certificate expiry diagnostic.
- Persistent check history, 24-hour observed check success percentage, incident timeline, recovery notifications and optional Resend delivery.
- Classic Ethernet PCAP IPv4/IPv6 base-header analysis; port-based protocol labels, no fabricated packet loss or payload retention.
- Text/JSON log analysis with descriptive rule-based signals; not a verified intrusion detector.
- Real-time WebSocket snapshots, polling fallback, historical charts and opt-in public status pages.

## Architecture

React / Vite / Tailwind / Recharts → FastAPI (JWT, REST, WebSocket) → PostgreSQL.
Celery Beat → Redis → Celery workers → approved targets → PostgreSQL → incident/alert outbox → Resend (optional).

The database uses transactional SQL, bound parameters, indexes, foreign keys and atomic scheduling leases. SQLite is supported for single-process local testing only; production uses PostgreSQL. The previous mock components remain in the repository history/source but are not routed by the new application.

## Run locally

1. Copy root `.env.example` to `.env`; replace the PostgreSQL password in both fields, configure a strong JWT secret and operator password, and list **exact** authorized public hostnames.
2. Run `docker compose up --build` to start PostgreSQL, Redis, API, worker and scheduler.
3. In a separate terminal: `cd frontend && npm ci && npm run dev`. Open http://localhost:5173.
4. Sign in with the configured operator credentials. Add one of the allowed hosts, e.g. your own service's health endpoint. Wait for the scheduled worker or select Check / wake.

API docs: http://localhost:8000/docs. Health endpoint: /health.

Without Docker, from backend run `pip install -r requirements.txt`, set the same environment variables, then `uvicorn main:app --port 8000`. With an external Redis and PostgreSQL, independently run `celery -A tasks.celery worker --loglevel=INFO` and `celery -A tasks.celery beat --loglevel=INFO`. Do not share a local SQLite file across independent machines.

## Deploy

- Frontend: existing Vercel project, frontend directory, Vite build, `VITE_API_BASE_URL` pointing to HTTPS API. Keep SPA rewrite for deep links.
- API: container or Python web service, one API process initially. Set database, Redis, credentials, authorized hosts and exact frontend origin.
- Worker and one Beat process: independently running services with same database and Redis. A sleeping free web service cannot provide reliable scheduling. Do not use monitoring to evade platform hosting restrictions.
- Configure optional Resend sender, recipient and key. Verify sender/domain in Resend.
- Set ingress authentication/rate limits when scaling. Restrict outbound networking to approved targets, block private ranges at network level too. Never expose DB/Redis publicly.

No cloud credentials included. No deployment or provider guarantees are implied by source code.

## Tests and verification

`cd backend && pip install -r requirements.txt httpx && python -m unittest discover -s tests -v`.
`cd frontend && npm ci && npm run build`.
CI runs these for pull requests.

Tests cover auth, blocked targets, duplicate monitors, concurrent leases, incident recovery, observed uptime, wake cooldown, public-page opt-in, log upload and PCAP parsing. The suite uses temporary SQLite and mocks external network probes; run independent Postgres/Redis integration and real authorized-target acceptance checks before production.

## Engineering trade-offs and limits

- Exact administrator allowlist; no arbitrary ports, redirects, private addresses, credentials or URL queries. TLS verification is never bypassed. DNS results are validated and pinned per connection. Only response headers are read, not response bodies. Restrict network egress in production as defense in depth.
- Uptime percentage is a ratio of observed checks, not an SLA guarantee; missed scheduling windows are not marked healthy. Check latency includes DNS/connection/HTTP headers; it is not ICMP ping.
- Two failed checks trigger an availability incident. Latency anomalies require five healthy observations and a threshold of max(1s, 3× historical median). Recovery is an observed successful check; cold start is suspected, not proven.
- PCAP supports classic Ethernet captures, not PCAPNG, advanced IPv6 extension decoding, TCP reassembly or exact packet-loss inference.
- Operator-only workspace, one-hour access token, no self-service signup or refresh-token rotation. Browser tab session storage is used. Production multi-tenant access and distributed rate limiting are future work.
- Optional DNS resolver comparison is implemented using configured public recursive resolvers; geographically distributed active propagation monitoring, cloud provider API integration, confirmed cold-start duration, advanced PCAP reassembly and benchmark-backed scalability claims are future work.
- Logs are bounded to 5 MB; raw uploaded data is not persisted. Check history is retained for 90 days on active monitors; other records require an operator retention policy.
