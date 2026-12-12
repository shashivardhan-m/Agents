"""Unit tests for API key generation and security."""

import pytest
import hashlib
import secrets


def test_api_key_generation():
    """Test that API keys are properly generated."""
    key_length = 32
    full_key = secrets.token_urlsafe(key_length)
    
    key_hash = hashlib.sha256(full_key.encode()).hexdigest()
    key_prefix = full_key[:8]
    
    assert len(full_key) > key_length
    assert len(key_hash) == 64  # SHA256 hex digest length
    assert len(key_prefix) == 8


def test_api_key_hash_verification():
    """Test that hashed keys can be verified."""
    key = "test-api-key-12345"
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    
    provided_hash = hashlib.sha256(key.encode()).hexdigest()
    
    assert provided_hash == key_hash


def test_api_key_hash_never_equals_original():
    """Verify the hash is not the original key."""
    key = "test-api-key-12345"
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    
    assert key_hash != key
    assert not key.startswith(key_hash[:10])


def test_key_prefix_extraction():
    """Test that key prefix is correctly extracted."""
    full_key = "abcdefghijklmnopqrstuvwxyz123456"
    key_prefix = full_key[:8]
    
    assert key_prefix == "abcdefgh"
    assert len(key_prefix) == 8