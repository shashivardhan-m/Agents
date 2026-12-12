# ADR-006: Multi-tenant Isolation

## Status

Accepted

## Context

Our platform must securely isolate data between organizations while supporting shared infrastructure. We need to prevent cross-tenant data access through all attack vectors.

## Decision

We will implement defense-in-depth tenant isolation using:
1. Database-level scoping (WHERE clauses on project_id/org_id)
2. Row-level security policies (future)
3. API key validation per request
4. Multi-tenant aware repository layer

## Alternatives Considered

### Separate Databases per Tenant
- **Pros**: Strong isolation, easy tenant deletion
- **Cons**: Higher cost, connection management, migration complexity
- **Decision**: Rejected for Phase 1; may reconsider for large deployments

### Schema-per-Tenant
- **Pros**: Good isolation within same database
- **Cons**: Connection pooling complexity, migration overhead
- **Decision**: Rejected; project_id scoping is simpler

### Shared Tables with Tenant ID
- **Pros**: Simple, cost-effective, easy cross-tenant analytics (admin view)
- **Cons**: Risk of query forgetting tenant scope
- **Decision**: Accepted with strict repository pattern

## Implementation Strategy

### 1. Repository Layer Enforcement

All repository methods require tenant context:

```python
class TraceRepository:
    def get_by_id(self, trace_id: UUID, project_id: UUID) -> Optional[Trace]:
        return self.session.query(Trace).filter(
            Trace.trace_id == trace_id,
            Trace.project_id == project_id  # Tenant scope
        ).first()
    
    def list(self, project_id: UUID, limit: int, offset: int) -> List[Trace]:
        return self.session.query(Trace).filter(
            Trace.project_id == project_id  # Tenant scope always first
        ).order_by(Trace.start_time.desc()).limit(limit).offset(offset).all()
```

### 2. Service Layer Validation

Services verify user has access to target tenant:

```python
class TraceService:
    def get_trace(self, trace_id: UUID, user: User, api_key: Optional[ApiKey]):
        trace = self.repository.get_by_id(trace_id, ...)
        if not trace:
            raise NotFoundError()
        
        self.auth_service.verify_project_access(user, api_key, trace.project_id)
        return trace
```

### 3. API Layer Context

FastAPI dependencies inject tenant context:

```python
def get_current_project(
    api_key: APIKey = Depends(validate_api_key),
) -> Project:
    return api_key.project

@app.get("/traces/{trace_id}")
def get_trace(
    trace_id: UUID,
    project: Project = Depends(get_current_project),
):
    return trace_service.get_by_id(trace_id, project.id)
```

### 4. User Context

User JWT contains organization IDs for validation:

```python
# Token generated at login
{
    "sub": "user-uuid",
    "org_ids": ["org-1", "org-2"],  # Max 10 orgs for now
}
```

## Cross-Tenant Access Prevention Tests

```python
def test_user_cannot_access_other_org_data():
    # User belongs to org-a but tries to access org-b project
    org_a = create_org("org-a")
    org_b = create_org("org-b")
    project_a = create_project(org_a)
    project_b = create_project(org_b)
    
    user = create_user(orgs=[org_a])
    api_key_b = create_api_key(project_b)
    trace_b = create_trace(project_b)
    
    # Test 1: User cannot access other org's traces
    with pytest.raises(ForbiddenError):
        trace_service.get_trace(trace_b.id, user, None)
    
    # Test 2: API key from wrong project cannot access traces
    with pytest.raises(ForbiddenError):
        trace_service.get_trace(trace_b.id, user, api_key_b)
```

## Tenant-Aware Queries

### Pagination with Tenant Scope
```python
def list_traces(self, project_id: UUID, page: int, page_size: int):
    offset = (page - 1) * page_size
    return self.session.query(Trace).filter(
        Trace.project_id == project_id
    ).order_by(Trace.start_time.desc()).limit(page_size).offset(offset).all()
```

### Analytics Aggregation
```python
def get_project_metrics(self, project_id: UUID):
    # All metrics automatically scoped to project
    return {
        "total_traces": self.session.query(func.count(Trace.trace_id))
        .filter(Trace.project_id == project_id).scalar(),
        ...
    }
```

## Row-Level Security (Future)

When PostgreSQL supports it in a later version:

```sql
-- Enable RLS on traces table
ALTER TABLE traces ENABLE ROW LEVEL SECURITY;

-- Policy: user must have access to project
CREATE POLICY trace_tenant_policy ON traces
FOR ALL TO PUBLIC
USING (project_id IN (
    SELECT p.id FROM projects p
    JOIN organization_memberships om ON p.org_id = om.org_id
    WHERE om.user_id = current_user_id() OR om.user_id = auth_user_id()
));
```

## Audit Logging for Tenant Access

All tenant-scoped operations logged:

```python
class AuditLog:
    action: str           # "trace_access", "project_view", etc.
    resource_type: str    # "trace", "project", etc.
    resource_id: UUID     # ID of accessed resource
    actor_id: Optional[UUID]  # User ID or None for API key
    sanitized_metadata: dict  # No sensitive data
```

## Consequences

### Positive
- Strong tenant isolation through defense-in-depth
- Simple shared infrastructure
- Easy to test tenant isolation
- Clear audit trail for access

### Negative
- Every query must include tenant filter
- Risk of forgetting tenant scope in new code
- Analytics require explicit cross-tenant queries for admins