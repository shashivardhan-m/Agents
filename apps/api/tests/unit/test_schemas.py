"""Unit tests for schema validation."""

import pytest
from datetime import datetime
from uuid import uuid4

from app.schemas import RegistrationRequest, LoginRequest, CreateProjectRequest, CreateApiKeyRequest
from app.schemas import TraceCreate, SpanCreate, Environment


def test_registration_request_valid():
    """Test valid registration request."""
    req = RegistrationRequest(
        email="test@example.com",
        password="securepassword123",
        name="Test User",
    )
    assert req.email == "test@example.com"
    assert req.name == "Test User"


def test_login_request():
    """Test login request creation."""
    req = LoginRequest(email="test@example.com", password="password")
    assert req.email == "test@example.com"
    assert req.password == "password"


def test_create_project_request():
    """Test project creation request."""
    req = CreateProjectRequest(
        name="Test Project",
        description="A test project",
        environment=Environment.DEVELOPMENT,
    )
    assert req.name == "Test Project"
    assert req.environment == Environment.DEVELOPMENT


def test_create_api_key_request():
    """Test API key creation request."""
    req = CreateApiKeyRequest(name="My API Key")
    assert req.name == "My API Key"


def test_span_create():
    """Test span creation schema."""
    from app.models import SpanType
    span = SpanCreate(
        span_id=str(uuid4()),
        span_name="Test Span",
        span_type=SpanType.LLM,
        start_time=datetime.utcnow(),
        provider="openai",
        model="gpt-4",
    )
    assert span.span_name == "Test Span"
    assert span.span_type == SpanType.LLM