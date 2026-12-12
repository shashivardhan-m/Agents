# ADR-005: Authentication and Authorization Strategy

## Status

Accepted

## Context

We need secure authentication and fine-grained authorization for multi-tenant data isolation while supporting both human users (via password) and programmatic access (via API keys).

## Decision

We will implement:
1. **Password-based authentication** using Passlib's Argon2id
2. **JWT tokens** for session management
3. **API key authentication** for SDK ingestion
4. **Role-based access control** with 4 roles per organization

## Alternatives Considered

### OAuth 2.0 / OIDC
- **Pros**: Standard, social login possible
- **Cons**: Complexity for Phase 1, requires external provider setup
- **Decision**: Defer to Phase 2; implement password auth for MVP

### Session-based Auth with Flask-Session
- **Pros**: Mature, simple
- **Cons**: Server-side state, harder to scale horizontally
- **Decision**: JWT preferred for stateless auth

### Magic Link Authentication
- **Pros**: No passwords
- **Cons**: Email dependency, security considerations
- **Decision**: Rejected; passwords are simpler for Phase 1

## Authentication Flow

### Password Authentication
1. User registers with email/password
2. Password hashed with Argon2id (sodium setting)
3. On login, verify password and issue JWT
4. JWT includes `sub` (user_id), `org_ids`, `exp`

### API Key Authentication
1. SDK sends `X-API-Key` header
2. Server looks up key hash in database
3. Validates key belongs to project
4. Key hash uses bcrypt with work factor 12

## Authorization Strategy

### Roles

| Role | Permissions |
|------|-------------|
| `owner` | All org/project permissions, transfer ownership |
| `admin` | Create/delete projects, manage API keys, view all traces |
| `developer` | Ingest traces, view traces in projects |
| `viewer` | Read-only access to traces and metrics |

### Permission Matrix

| Action | owner | admin | developer | viewer |
|--------|-------|-------|-----------|--------|
| Create project | ✓ | ✓ | ✗ | ✗ |
| Delete project | ✓ | ✓ | ✗ | ✗ |
| List projects | ✓ | ✓ | ✓ | ✓ |
| Get project | ✓ | ✓ | ✓ | ✓ |
| Create API key | ✓ | ✓ | ✗ | ✗ |
| List API keys | ✓ | ✓ | ✗ | ✗ |
| Revoke API key | ✓ | ✓ | ✗ | ✗ |
| Ingest trace | ✓ | ✓ | ✓ | ✗ |
| Get trace | ✓ | ✓ | ✓ | ✓ |
| List traces | ✓ | ✓ | ✓ | ✓ |
| Get metrics | ✓ | ✓ | ✓ | ✓ |

## API Key Security

- **Generation**: `secrets.token_urlsafe(32)` for 256-bit entropy
- **Storage**: bcrypt hash, never store plaintext
- **Display**: Full key shown only once at creation
- **Prefix**: First 8 characters for identification
- **Revocation**: Set `revoked_at` timestamp (never delete)
- **Expiration**: Optional `expires_at` field

## Token Management

```python
# JWT Configuration
SECRET_KEY = os.environ["SECRET_KEY"]  # 32+ chars
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

# Token Payload
{
    "sub": "user-uuid",
    "org_ids": ["org-uuid-1", "org-uuid-2"],
    "role": "developer",
    "exp": 1234567890,
    "iat": 1234567800,
    "jti": "unique-token-id"  # For revocation if needed
}
```

## Cross-Tenant Protection

Every project-scoped query must verify:
1. User belongs to organization that owns the project, OR
2. API key belongs to the project

```python
def get_trace(trace_id: UUID, current_user: User, api_key: Optional[ApiKey]):
    # Verify tenant access
    if api_key:
        assert api_key.project_id == trace.project_id
    else:
        assert trace.project.org_id in current_user.org_ids
    return trace
```

## Consequences

### Positive
- Industry-standard Argon2id for passwords
- Stateless JWT for scalability
- Secure API key handling
- Clear RBAC model

### Negative
- Need to implement password reset (deferred to Phase 2)
- Token revocation requires additional complexity (mitigated by short expiration)