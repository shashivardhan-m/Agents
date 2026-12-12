"""Unit tests for database models."""

import pytest
from uuid import uuid4

from app.models import User, Organization, Role, AccountStatus, OrganizationMembership, Environment, MembershipStatus, TraceStatus, SpanType


def test_user_model():
    """Test User model creation."""
    user = User(
        id=uuid4(),
        email="test@example.com",
        hashed_password="hashed_password",
        name="Test User",
        status=AccountStatus.ACTIVE,
    )
    assert user.email == "test@example.com"
    assert user.name == "Test User"
    assert user.status == AccountStatus.ACTIVE


def test_organization_model():
    """Test Organization model creation."""
    org = Organization(
        id=uuid4(),
        name="Test Org",
        slug="test-org",
    )
    assert org.name == "Test Org"
    assert org.slug == "test-org"


def test_membership_model():
    """Test OrganizationMembership model creation."""
    membership = OrganizationMembership(
        user_id=str(uuid4()),
        org_id=str(uuid4()),
        role=Role.ADMIN,
        status=MembershipStatus.ACTIVE,
    )
    assert membership.role == Role.ADMIN
    assert membership.status == MembershipStatus.ACTIVE
