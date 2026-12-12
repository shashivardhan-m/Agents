# ADR-008: Sensitive Data Collection and Retention

## Status

Accepted

## Context

AI agent traces may contain sensitive information including PII, API keys, passwords, and proprietary data. We need a policy that balances debugging capability with privacy protection.

## Decision

We will implement:
1. **Opt-in content capture** (disabled by default)
2. **Client-side redaction** of sensitive patterns
3. **Server-side validation** and redaction in background workers
4. **Configurable retention policies** via environment variables
5. **Clear data deletion mechanisms** for GDPR compliance

## Alternatives Considered

### Store Everything by Default
- **Pros**: Full debugging capability, no configuration needed
- **Cons**: Legal/compliance risk, storage cost increases
- **Decision**: Rejected; we need privacy-first defaults

### Full Redaction Always
- **Pros**: Maximum privacy protection
- **Cons**: Cannot debug many real issues, reduced utility
- **Decision**: Rejected; opt-in provides better balance

### End-to-End Encryption
- **Pros**: Data protected even from server operators
- **Cons**: Increases SDK complexity, key management, performance impact
- **Decision**: Deferred to Phase 3

## Content Capture Default

```python
# Default settings - capture_content=False
client = Client(
    api_key="key",
    capture_content=False,  # OPT OUT by default
)
```

## Sensitive Data Patterns to Redact

### Client-side (in SDK)
```python
SENSITIVE_PATTERNS = [
    # API keys and tokens
    rb"(?i)(?:api[-_ ]?key|token|auth)[\"':\s]*[a-z0-9_\-\.]{16,}",
    rb"Bearer\s+[A-Za-z0-9_\-\.]{20,}",
    rb"x-api-key[:\s]+[A-Za-z0-9_\-]{16,}",
    
    # Passwords
    rb"(?i)(?:password|passwd|pwd)[\"':\s]*['\"`]([^'\s`]{4,})['\"`]",
    
    # Credit cards (basic pattern)
    rb"\b\d{4}[-\s]?\d{4}[-\s]?\d{4}[-\s]?\d{4}\b",
    
    # Email partial redaction
    rb"[a-zA-Z0-9._%+-]+@([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})",
]
```

### Server-side (in workers)
The server re-scans all incoming data for patterns that might have been missed by the client SDK, ensuring additional protection layers.

## Data Retention Policy

| Data Type | Default Retention | Configuration |
|-----------|-------------------|---------------|
| Traces | 90 days | `RETENTION_DAYS` env var |
| Spans | 90 days | Same as traces |
| Audit Logs | 365 days | `AUDIT_RETENTION_DAYS` |
| User Accounts | Indefinite (until deletion) | GDPR compliance required |
| API Keys | After revocation: 365 days | Security audit trail |

## Data Deletion

### User-Requested Deletion
```python
@router.delete("/me")
def delete_account(current_user: User):
    # 1. Delete user record
    # 2. Anonymize audit logs containing user ID
    # 3. Notify organization admin (optional)
    # 4. Mark traces for deletion (if user owns them)
    pass
```

### Organization Deletion
When an organization is deleted, all associated data (projects, traces, API keys) is marked for deletion and removed according to retention policies.

## Secure Storage Practices

### API Key Storage
```python
def store_api_key(key: str) -> ApiKey:
    key_hash = bcrypt.hashpw(key.encode(), bcrypt.gensalt(rounds=12))
    key_prefix = key[:8]  # First 8 chars for identification
    
    return ApiKey(
        key_hash=key_hash,
        key_prefix=key_prefix,
        ...
    )

def verify_api_key(key: str, stored_hash: str) -> bool:
    provided_hash = hashlib.sha256(key.encode()).hexdigest()
    return secrets.compare_digest(provided_hash, stored_hash)
```

### Never Return Hashes
API responses include the key prefix for identification but never return the stored hash or full key after creation:

```json
{
    "id": "key-uuid",
    "name": "my-key",
    "key_prefix": "abc12345",
    "created_at": "2024-01-01T00:00:00Z"
}
```

## Audit Logging

All security-relevant actions are logged with sanitized metadata:

```python
class AuditLog:
    action: str           # "auth.login", "trace.create", "api_key.revoke"
    actor_id: Optional[UUID]  # User ID or None
    resource_type: str    # "user", "org", "project", "trace", "api_key"
    resource_id: UUID     # ID of resource
    timestamp: datetime
    sanitized_metadata: dict  # No secrets, redacted PII
```

Example audit record (never contains secrets):
```json
{
    "action": "api_key.create",
    "actor_id": "user-uuid",
    "resource_type": "api_key",
    "resource_id": "key-uuid",
    "timestamp": "2024-01-01T12:00:00Z",
    "sanitized_metadata": {
        "project_id": "project-uuid",
        "name": "ci-cd-key",
        "prefix": "abc12345"
    }
}
```

## Trust Boundaries

```
┌─────────────────┐
│  Client App     │  (Attacker may control)
└────────┬────────┘
         │ API Key
         ▼
┌─────────────────┐
│  SDK Library    │  (Trust: open source, reviewed)
└────────┬────────┘
         │ HTTP + Redaction
         ▼
┌─────────────────┐
│  API Gateway    │  (Validate auth, rate limit)
└────────┬────────┘
         │ Authenticated Request
         ▼
┌─────────────────┐
│  FastAPI App    │  (Process, validate, log)
└────────┬────────┘
         │ Database
         ▼
┌─────────────────┐
│  PostgreSQL     │  (Durable, encrypted at rest)
└─────────────────┘
```

## Known Limitations

1. **Regex redaction is not foolproof**: Sophisticated prompt injection may evade pattern matching
2. **Content capture is opt-in**: Teams must explicitly enable to debug
3. **No end-to-end encryption**: Data visible to server operators
4. **Retention must be configured**: Organizations may need shorter retention
5. **Deleted data may persist in logs**: Audit log redaction is not retroactive

## Consequences

### Positive
- Privacy-first defaults protect user data
- Compliance-friendly data handling
- Clear audit trail for security investigations
- Configurable retention meets regulatory needs

### Negative
- Some debugging capability requires opt-in
- Redaction may catch false positives
- Need processes for deletion requests