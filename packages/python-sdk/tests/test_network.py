"""Tests for the synchronous Client with network calls."""

import pytest
from unittest.mock import MagicMock, patch, mock_open
import httpx
import orjson
from datetime import datetime
from uuid import uuid4

from agent_reliability import Client


def test_flush_sends_to_server():
    """Test that flush properly submits traces."""
    client = Client(
        api_key="test-api-key-12345",
        base_url="http://localhost:8000",
    )

    with patch.object(client, '_http_client') as mock_http:
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_http.post.return_value = mock_response

        with client.trace("test-trace") as trace:
            with client.span("test-span", span_type="custom"):
                pass

        client.flush()

        mock_http.post.assert_called_once()
        call_args = mock_http.post.call_args
        assert "/api/v1/traces/batch" in str(call_args)


def test_buffer_auto_flush():
    """Test that buffer auto-flushes when full."""
    client = Client(
        api_key="test-key",
        buffer_size=2,
    )

    with patch.object(client, '_http_client') as mock_http:
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_http.post.return_value = mock_response

        for i in range(3):
            with client.trace(f"trace-{i}"):
                pass

        assert len(client._buffer) == 0 or len(mock_http.post.call_args_list) >= 1


def test_error_handling():
    """Test that network errors don't crash the application."""
    client = Client(
        api_key="test-key",
        max_retries=1,
    )

    with patch.object(client, '_http_client') as mock_http:
        mock_http.post.side_effect = httpx.ConnectError("Connection failed")

        with client.trace("test-trace"):
            pass

        client.flush()

        assert len(client._buffer) > 0