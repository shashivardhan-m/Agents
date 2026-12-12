# Worker Fencing and Lease Ownership

At-least-once task queues require ownership fencing because leases can expire during stop-the-world pauses or network partitions. Issuing a unique monotonic lock version plus per-attempt token at claim time, and re-checking both inside a row lock before committing downstream side effects or failure transitions, prevents stale workers from overwriting newer runs.
