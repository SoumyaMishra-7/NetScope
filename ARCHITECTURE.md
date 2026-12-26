# NetScope X technical architecture

```mermaid
flowchart TD
  UI[React dashboard] --> API[FastAPI REST and WebSocket]
  API --> DB[(PostgreSQL)]
  Beat[Independent Celery Beat] --> Q[(Redis broker)]
  Q --> W[Celery worker]
  W --> Lease[Transactional monitor lease]
  Lease --> DB
  W --> Guard[Exact host allowlist and public DNS pinning]
  Guard --> Target[Authorized HTTP or HTTPS target]
  W --> DB
  DB --> Incident[Incident state and alert outbox]
  Incident --> Notify[Optional Resend delivery]
  API --> Parser[Bounded log or PCAP parser]
  Parser --> DB
```

## Persistence

- ns_monitors: target, schedule, lease token and expiry, public status opt-in.
- ns_checks: timestamp, availability, status, latency, structured evidence, optional wake action.
- ns_incidents: availability/latency incident start/end, evidence and monitor foreign key.
- ns_uploads: only summary and filename, no raw log or packet payload.
- ns_alerts: persistent notification outbox with retry lease and delivery state.

Workers claim via conditional updates, use leases for crash recovery, and record only if still owning the lease. Incidents are deduplicated by a partial unique index. WebSocket clients receive measured snapshots rather than synthetic events; the UI also periodically fetches state.

## Deployment acceptance

Verify credentials, target ownership, DNS/TLS checks, recurring worker execution, an actual authorized temporary outage and recovery, optional notification delivery, frontend build, database persistence after restart, and blocked private targets. Run load tests before claiming throughput or latency improvements.
