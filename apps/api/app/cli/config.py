"""CLI configuration management."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass
class CLIConfig:
    """CLI configuration."""

    api_url: str = "http://localhost:8000"
    api_key: str | None = None
    access_token: str | None = None
    org_id: str | None = None
    project_id: str | None = None
    output_format: str = "table"
    verbose: bool = False
    timeout: int = 30

    def to_dict(self) -> dict[str, Any]:
        return {
            "api_url": self.api_url,
            "api_key": "***" if self.api_key else None,
            "access_token": "***" if self.access_token else None,
            "org_id": self.org_id,
            "project_id": self.project_id,
            "output_format": self.output_format,
            "verbose": self.verbose,
            "timeout": self.timeout,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CLIConfig:
        return cls(
            api_url=data.get("api_url", "http://localhost:8000"),
            api_key=data.get("api_key"),
            access_token=data.get("access_token"),
            org_id=data.get("org_id"),
            project_id=data.get("project_id"),
            output_format=data.get("output_format", "table"),
            verbose=data.get("verbose", False),
            timeout=data.get("timeout", 30),
        )


def load_config(path: str | Path) -> CLIConfig:
    """Load configuration from YAML or JSON file."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    with open(path) as f:
        if path.suffix in (".yaml", ".yml"):
            data = yaml.safe_load(f)
        elif path.suffix == ".json":
            data = json.load(f)
        else:
            raise ValueError(f"Unsupported config format: {path.suffix}")

    if not data:
        return CLIConfig()

    return CLIConfig.from_dict(data)


def save_config(config: CLIConfig, path: str | Path) -> None:
    """Save configuration to YAML file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with open(path, "w") as f:
        yaml.safe_dump(config.to_dict(), f, default_flow_style=False)


def get_default_config_path() -> Path:
    """Get default config file path."""
    return Path.home() / ".arp" / "config.yaml"
