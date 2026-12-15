"""Notification service for alert delivery (webhook, Slack, email) with SSRF protection."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import socket
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field, field_validator

from app.core.config import settings


class NotificationChannel(StrEnum):
    WEBHOOK = "webhook"
    SLACK = "slack"
    EMAIL = "email"
    IN_APP = "in_app"


class WebhookAuthType(StrEnum):
    NONE = "none"
    BEARER_TOKEN = "bearer_token"
    HMAC_SHA256 = "hmac_sha256"
    BASIC_AUTH = "basic_auth"


# SSRF Protection: Private IP ranges that should not be accessible
PRIVATE_IP_RANGES = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # Link-local
    ipaddress.ip_network("::1/128"),  # IPv6 localhost
    ipaddress.ip_network("fe80::/10"),  # IPv6 link-local
    ipaddress.ip_network("fc00::/7"),  # IPv6 unique local
]

# Metadata service IPs
METADATA_IPS = [
    "169.254.169.254",  # AWS, GCP, Azure metadata
    "metadata.google.internal",
    "metadata.azure.com",
    "169.254.169.253",  # Azure IMDS
]


class SSRFError(Exception):
    """Raised when SSRF protection blocks a request."""

    pass


def validate_url_for_ssrf(url: str, allow_private: bool = False) -> None:
    """Validate URL against SSRF protection rules."""
    parsed = urlparse(url)

    # Block non-HTTP(S) schemes
    if parsed.scheme not in ("http", "https"):
        raise SSRFError(f"Unsupported scheme: {parsed.scheme}")

    hostname = parsed.hostname or ""

    # Block metadata service hostnames
    if hostname in METADATA_IPS or any(h in hostname for h in METADATA_IPS if isinstance(h, str)):
        raise SSRFError("Access to metadata service is blocked")

    # Resolve hostname to IP
    try:
        # Get all IPs for the hostname
        infos = socket.getaddrinfo(hostname, None)
        ips = {info[4][0] for info in infos}
    except socket.gaierror as e:
        raise SSRFError(f"Could not resolve hostname: {hostname}") from e

    if not allow_private:
        if hostname.lower() in {"localhost", "localhost.localdomain"}:
            raise SSRFError(f"Access to loopback hostname blocked: {hostname}")
        for ip_str in ips:
            try:
                ip = ipaddress.ip_address(ip_str)
                mapped = getattr(ip, "ipv4_mapped", None)
                candidates = [ip] + ([mapped] if mapped is not None else [])
                for cand in candidates:
                    if (
                        cand.is_private
                        or cand.is_loopback
                        or cand.is_link_local
                        or cand.is_reserved
                        or cand.is_multicast
                        or cand.is_unspecified
                        or any(cand in private_range for private_range in PRIVATE_IP_RANGES)
                    ):
                        raise SSRFError(f"Access to private IP range blocked: {ip_str}")
            except ValueError:
                continue


def verify_webhook_signature(
    payload: bytes,
    *,
    secret: str,
    signature_header: str,
    timestamp_header: str | None = None,
    max_age_seconds: int = 300,
) -> bool:
    """Verify HMAC-SHA256 webhook signature with optional replay timestamp window."""
    if timestamp_header is not None:
        try:
            ts = int(timestamp_header)
        except ValueError:
            return False
        if abs(int(datetime.now(UTC).timestamp()) - ts) > max_age_seconds:
            return False
        signed_bytes = f"{ts}.".encode() + payload
        expected = hmac.new(secret.encode(), signed_bytes, hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature_header, f"v1={expected}")
    expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature_header, f"sha256={expected}")


@dataclass
class WebhookConfig:
    url: str
    auth_type: WebhookAuthType = WebhookAuthType.NONE
    auth_token: str | None = None
    hmac_secret: str | None = None
    username: str | None = None
    password: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    timeout: int = 10
    allow_private_ips: bool = False
    verify_ssl: bool = True

    def prepare_headers(self, payload: bytes) -> dict[str, str]:
        import uuid as _uuid

        headers = dict(self.headers)
        headers["Content-Type"] = "application/json"
        headers["User-Agent"] = "AgentReliabilityPlatform/1.0"
        ts = str(int(datetime.now(UTC).timestamp()))
        headers["X-Webhook-Timestamp"] = ts
        headers["X-Webhook-Id"] = str(_uuid.uuid4())

        if self.auth_type == WebhookAuthType.BEARER_TOKEN and self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        elif self.auth_type == WebhookAuthType.HMAC_SHA256 and self.hmac_secret:
            signature = hmac.new(
                self.hmac_secret.encode(),
                payload,
                hashlib.sha256,
            ).hexdigest()
            replay_sig = hmac.new(
                self.hmac_secret.encode(),
                f"{ts}.".encode() + payload,
                hashlib.sha256,
            ).hexdigest()
            headers["X-Signature"] = f"sha256={signature}"
            headers["X-Webhook-Signature"] = f"v1={replay_sig}"
        elif self.auth_type == WebhookAuthType.BASIC_AUTH and self.username and self.password:
            import base64

            credentials = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
            headers["Authorization"] = f"Basic {credentials}"

        return headers


@dataclass
class SlackConfig:
    webhook_url: str
    channel: str | None = None
    username: str = "Agent Reliability Platform"
    icon_emoji: str = ":warning:"
    timeout: int = 10


@dataclass(kw_only=True)
class EmailConfig:
    smtp_host: str
    smtp_port: int = 587
    username: str
    password: str
    from_email: str
    from_name: str = "Agent Reliability Platform"
    use_tls: bool = True
    timeout: int = 30


class NotificationPayload(BaseModel):
    """Standard notification payload."""

    alert_id: str
    alert_name: str
    severity: str
    metric: str
    value: float | None
    threshold: float
    operator: str
    project_id: str
    org_id: str
    fired_at: datetime
    message: str
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("fired_at", mode="before")
    @classmethod
    def parse_fired_at(cls, v):
        if isinstance(v, str):
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        return v


class NotificationService:
    """Service for sending notifications via multiple channels."""

    def __init__(self):
        self.webhook_configs: dict[str, WebhookConfig] = {}
        self.slack_configs: dict[str, SlackConfig] = {}
        self.email_config: EmailConfig | None = None

    def register_webhook(self, name: str, config: WebhookConfig) -> None:
        self.webhook_configs[name] = config

    def register_slack(self, name: str, config: SlackConfig) -> None:
        self.slack_configs[name] = config

    def set_email_config(self, config: EmailConfig) -> None:
        self.email_config = config

    async def _post_webhook_config(
        self,
        config: WebhookConfig,
        payload: NotificationPayload,
        *,
        max_retries: int = 2,
    ) -> dict[str, Any]:
        """Validate SSRF and deliver webhook with bounded retry and redirects disabled."""
        try:
            validate_url_for_ssrf(config.url, config.allow_private_ips)
        except SSRFError as e:
            return {"success": False, "error": f"SSRF protection: {e}", "attempts": 0}

        json_payload = payload.model_dump_json().encode()
        last_error: dict[str, Any] = {"success": False, "error": "Unknown error", "attempts": 0}
        async with httpx.AsyncClient(
            timeout=config.timeout,
            verify=config.verify_ssl,
            follow_redirects=False,
        ) as client:
            for attempt in range(max_retries + 1):
                headers = config.prepare_headers(json_payload)
                try:
                    response = await client.post(
                        config.url,
                        content=json_payload,
                        headers=headers,
                    )
                    if response.is_redirect or response.status_code in {301, 302, 303, 307, 308}:
                        return {
                            "success": False,
                            "error": (
                                f"SSRF protection: HTTP redirect {response.status_code} rejected"
                            ),
                            "attempts": attempt + 1,
                        }
                    if response.status_code in {429, 500, 502, 503, 504} and attempt < max_retries:
                        import asyncio

                        await asyncio.sleep(min(0.15 * (2**attempt), 1.0))
                        last_error = {
                            "success": False,
                            "error": f"HTTP {response.status_code}",
                            "attempts": attempt + 1,
                        }
                        continue
                    response.raise_for_status()
                    return {
                        "success": True,
                        "status_code": response.status_code,
                        "attempts": attempt + 1,
                    }
                except httpx.HTTPStatusError as e:
                    return {
                        "success": False,
                        "error": f"HTTP {e.response.status_code}",
                        "details": e.response.text[:300],
                        "attempts": attempt + 1,
                    }
                except httpx.RequestError as e:
                    last_error = {
                        "success": False,
                        "error": f"Request failed: {e}",
                        "attempts": attempt + 1,
                    }
                    if attempt < max_retries:
                        import asyncio

                        await asyncio.sleep(min(0.15 * (2**attempt), 1.0))
                        continue
        return last_error

    async def send_webhook(
        self,
        config_name: str,
        payload: NotificationPayload,
    ) -> dict[str, Any]:
        """Send notification via registered webhook."""
        config = self.webhook_configs.get(config_name)
        if not config:
            return {"success": False, "error": f"Webhook config '{config_name}' not found"}
        return await self._post_webhook_config(config, payload)

    async def send_slack(
        self,
        config_name: str,
        payload: NotificationPayload,
    ) -> dict[str, Any]:
        """Send notification via Slack webhook."""
        config = self.slack_configs.get(config_name)
        if not config:
            return {"success": False, "error": f"Slack config '{config_name}' not found"}

        # SSRF validation
        try:
            validate_url_for_ssrf(config.webhook_url)
        except SSRFError as e:
            return {"success": False, "error": f"SSRF protection: {e}"}

        # Format for Slack
        color_map = {
            "critical": "#ff0000",
            "high": "#ff6600",
            "medium": "#ffcc00",
            "low": "#00cc00",
        }
        color = color_map.get(payload.severity.lower(), "#808080")

        slack_payload = {
            "channel": config.channel,
            "username": config.username,
            "icon_emoji": config.icon_emoji,
            "attachments": [
                {
                    "color": color,
                    "title": f"🚨 Alert: {payload.alert_name}",
                    "fields": [
                        {"title": "Severity", "value": payload.severity.upper(), "short": True},
                        {"title": "Metric", "value": payload.metric, "short": True},
                        {"title": "Value", "value": str(payload.value), "short": True},
                        {
                            "title": "Threshold",
                            "value": f"{payload.operator} {payload.threshold}",
                            "short": True,
                        },
                        {"title": "Project", "value": payload.project_id, "short": True},
                        {"title": "Fired At", "value": payload.fired_at.isoformat(), "short": True},
                    ],
                    "text": payload.message,
                    "footer": "Agent Reliability Platform",
                    "ts": int(payload.fired_at.timestamp()),
                }
            ],
        }

        if config.channel:
            slack_payload["channel"] = config.channel

        try:
            async with httpx.AsyncClient(timeout=config.timeout) as client:
                response = await client.post(
                    config.webhook_url,
                    json=slack_payload,
                )
                response.raise_for_status()
                return {"success": True, "status_code": response.status_code}
        except httpx.HTTPStatusError as e:
            return {
                "success": False,
                "error": f"HTTP {e.response.status_code}",
                "details": e.response.text,
            }
        except httpx.RequestError as e:
            return {"success": False, "error": f"Request failed: {e}"}

    async def send_email(
        self,
        payload: NotificationPayload,
        to_emails: list[str],
    ) -> dict[str, Any]:
        """Send notification via email."""
        if not self.email_config:
            return {"success": False, "error": "Email not configured"}

        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText

        subject = f"[ARP Alert] {payload.alert_name} - {payload.severity.upper()}"

        body = f"""
Alert: {payload.alert_name}
Severity: {payload.severity.upper()}
Metric: {payload.metric}
Value: {payload.value}
Threshold: {payload.operator} {payload.threshold}
Project: {payload.project_id}
Organization: {payload.org_id}
Fired At: {payload.fired_at.isoformat()}

Message: {payload.message}

Details:
{json.dumps(payload.details, indent=2)}
        """

        msg = MIMEMultipart()
        msg["From"] = f"{self.email_config.from_name} <{self.email_config.from_email}>"
        msg["To"] = ", ".join(to_emails)
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        try:
            if self.email_config.use_tls:
                server = smtplib.SMTP(
                    self.email_config.smtp_host,
                    self.email_config.smtp_port,
                    timeout=self.email_config.timeout,
                )
                server.starttls()
            else:
                server = smtplib.SMTP_SSL(
                    self.email_config.smtp_host,
                    self.email_config.smtp_port,
                    timeout=self.email_config.timeout,
                )

            server.login(self.email_config.username, self.email_config.password)
            server.send_message(msg)
            server.quit()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": f"Email send failed: {e}"}

    async def send_notification(
        self,
        payload: NotificationPayload,
        channels: list[Any],
    ) -> dict[str, Any]:
        """Send notification to multiple channels (string names or structured dicts)."""
        results: dict[str, Any] = {}

        for idx, raw_channel in enumerate(channels):
            if isinstance(raw_channel, str):
                channel_config: dict[str, Any] = {"type": raw_channel}
            elif isinstance(raw_channel, dict):
                channel_config = raw_channel
            else:
                continue

            channel_type = channel_config.get("type")
            channel_name = channel_config.get("name")
            inline_url = channel_config.get("url") or channel_config.get("target")

            if channel_type == "webhook" and inline_url:
                secret = channel_config.get("secret") or channel_config.get("hmac_secret")
                cfg = WebhookConfig(
                    url=str(inline_url),
                    auth_type=WebhookAuthType.HMAC_SHA256 if secret else WebhookAuthType.NONE,
                    hmac_secret=str(secret) if secret else None,
                    timeout=int(channel_config.get("timeout", 5)),
                    allow_private_ips=bool(
                        channel_config.get("allow_private_ips", settings.ALLOW_PRIVATE_WEBHOOKS)
                    ),
                )
                key = str(channel_name or f"webhook_{idx}")
                results[key] = await self._post_webhook_config(
                    cfg,
                    payload,
                    max_retries=int(channel_config.get("max_retries", 2)),
                )
            elif channel_type == "webhook" and channel_name:
                results[str(channel_name)] = await self.send_webhook(str(channel_name), payload)
            elif channel_type == "slack" and channel_name:
                results[str(channel_name)] = await self.send_slack(str(channel_name), payload)
            elif channel_type == "email":
                to_emails = channel_config.get("to", [])
                if to_emails:
                    results["email"] = await self.send_email(payload, to_emails)
                else:
                    results["email"] = {"success": False, "error": "No email recipients specified"}
            elif channel_type == "in_app":
                results["in_app"] = {"success": True, "note": "In-app notification created via API"}
            else:
                results[str(channel_name or channel_type or f"channel_{idx}")] = {
                    "success": False,
                    "error": "Unknown channel type",
                }

        return {
            "alert_id": payload.alert_id,
            "results": results,
            "all_succeeded": all(r.get("success", False) for r in results.values()),
        }


class LocalTestReceiver:
    """Local test receiver for webhook testing (SSRF-safe)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8080):
        self.host = host
        self.port = port
        self.received: list[dict[str, Any]] = []
        self._server = None

    async def start(self) -> None:
        from aiohttp import web

        async def handler(request: web.Request) -> web.Response:
            try:
                body = await request.json()
            except Exception:
                body = await request.text()

            self.received.append(
                {
                    "timestamp": datetime.now(UTC).isoformat(),
                    "headers": dict(request.headers),
                    "body": body,
                    "method": request.method,
                    "path": request.path,
                }
            )
            return web.json_response({"status": "received", "count": len(self.received)})

        app = web.Application()
        app.router.add_post("/webhook", handler)
        app.router.add_post("/", handler)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, self.host, self.port)
        await site.start()
        self._runner = runner

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()

    def get_received(self) -> list[dict[str, Any]]:
        return self.received

    def clear(self) -> None:
        self.received.clear()


def create_notification_service_from_settings() -> NotificationService:
    """Create notification service from environment settings."""
    service = NotificationService()

    # Webhooks from settings
    if hasattr(settings, "WEBHOOK_CONFIGS") and settings.WEBHOOK_CONFIGS:
        for name, config in settings.WEBHOOK_CONFIGS.items():
            service.register_webhook(name, WebhookConfig(**config))

    # Slack from settings
    if hasattr(settings, "SLACK_CONFIGS") and settings.SLACK_CONFIGS:
        for name, config in settings.SLACK_CONFIGS.items():
            service.register_slack(name, SlackConfig(**config))

    # Email from settings
    if hasattr(settings, "EMAIL_CONFIG") and settings.EMAIL_CONFIG:
        service.set_email_config(EmailConfig(**settings.EMAIL_CONFIG))

    return service
