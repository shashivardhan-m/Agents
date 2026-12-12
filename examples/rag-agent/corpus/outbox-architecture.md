# Transactional Outbox Architecture Notes

When PostgreSQL acts as both the system of record and the work queue source of truth, persisting an outbox row inside the same ACID transaction as the primary entity eliminates dual-write races. If a downstream broker such as Redis becomes temporarily unavailable, committed outbox records remain durable on disk and are drained via `SELECT ... FOR UPDATE SKIP LOCKED` once connectivity resumes.
