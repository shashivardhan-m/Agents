"""Tests for the synchronous Client."""

import pytest
from unittest.mock import MagicMock, patch
from datetime import datetime
from uuid import uuid4

from agent_reliability import Client


def test_client_initialization():
    """Test client can be initialized with valid credentials."""
    client = Client(
        api_key="test-api-key-12345",
        base_url="http://localhost:8000",
    )
    
    assert client._api_key == "test-api-key-12345"
    assert client._base_url == "http://localhost:8000"
    assert client.api_key_prefix == "test-api"
    client.close()


def test_client_rejects_empty_api_key():
    """Test client rejects empty API key."""
    with pytest.raises(ValueError):
        Client(api_key="")


def test_client_context_manager():
    """Test client can be used as context manager."""
    with Client(api_key="test-key") as client:
        assert client._api_key == "test-key"


def test_trace_creation():
    """Test trace context manager creation."""
    with Client(api_key="test-key") as client:
        trace = client.trace("test-trace")
        assert trace.trace_id is not None
        assert trace.name == "test-trace"


def test_span_creation():
    """Test span can be created within trace context."""
    with Client(api_key="test-key") as client:
        with client.trace("test-trace") as trace:
            span = client.span("test-span", span_type="llm")
            assert span.name == "test-span"
            assert span.span_type == "llm"


def test_token_usage_recording():
    """Test token usage can be recorded on span."""
    with Client(api_key="test-key") as client:
        with client.trace("test-trace") as trace:
            with client.span("llm-call", span_type="llm") as span:
                span.set_token_usage(input_tokens=100, output_tokens=50)
                assert span._input_tokens == 100
                assert span._output_tokens == 50
                assert span._total_tokens == 150


def test_span_attributes():
    """Test span attributes can be set."""
    with Client(api_key="test-key") as client:
        with client.trace("test-trace") as trace:
            with client.span("test-span", span_type="custom") as span:
                span.set_attribute("provider", "openai")
                span.set_attribute("model", "gpt-4")
                assert span._attributes["provider"] == "openai"
                assert span._attributes["model"] == "gpt-4"


def test_span_to_dict():
    """Test span can be serialized to dict."""
    span = MagicMock()
    span._span_id = str(uuid4())
    span._trace_id = str(uuid4())
    span._span_name = "test-span"
    span._span_type = "llm"
    span._parent_span_id = None
    span._start_time = datetime.utcnow()
    span._end_time = datetime.utcnow()
    span._status = "ended"
    span._attributes = {}
    span._input_tokens = 100
    span._output_tokens = 50
    span._total_tokens = 150
    span._provider = "openai"
    span._model = "gpt-4"

    from agent_reliability.span import Span
    span_obj = Span(
        client=None,
        trace_id=span._trace_id,
        span_id=span._span_id,
        name=span._span_name,
        span_type=span._span_type,
        start_time=span._start_time,
    )
    span_obj._end_time = span._end_time
    span_obj._status = "ended"
    span_obj._attributes = span._attributes
    span_obj._input_tokens = span._input_tokens
    span_obj._output_tokens = span._output_tokens
    span_obj._total_tokens = span._total_tokens
    span_obj._provider = span._provider
    span_obj._model = span._model

    result = span_obj.to_dict()
    
    assert result["span_id"] == span._span_id
    assert result["trace_id"] == span._trace_id
    assert result["span_name"] == span._span_name
    assert result["span_type"] == span._span_type