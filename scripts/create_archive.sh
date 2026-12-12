#!/bin/sh
set -eu

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
OUT_DIR="${1:-$REPO_ROOT/dist}"
ARCHIVE_NAME="${2:-agent-reliability-platform-src.tar.gz}"

mkdir -p "$OUT_DIR"
OUT_DIR_REAL="$(cd "$OUT_DIR" && pwd)"

REPO_ROOT_ENV="$REPO_ROOT" OUT_DIR_ENV="$OUT_DIR_REAL" ARCHIVE_NAME_ENV="$ARCHIVE_NAME" python3 - <<'PY'
import os
import stat
import sys
import tarfile
import zipfile
from pathlib import Path

repo_root = Path(os.environ["REPO_ROOT_ENV"]).resolve()
out_dir = Path(os.environ["OUT_DIR_ENV"]).resolve()
archive_name = os.environ["ARCHIVE_NAME_ENV"]

if archive_name.endswith(".tar.gz"):
    tar_path = out_dir / archive_name
    zip_path = out_dir / f"{archive_name[:-7]}.zip"
elif archive_name.endswith(".zip"):
    zip_path = out_dir / archive_name
    tar_path = out_dir / f"{archive_name[:-4]}.tar.gz"
else:
    tar_path = out_dir / f"{archive_name}.tar.gz"
    zip_path = out_dir / f"{archive_name}.zip"

EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__MACOSX",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".next",
    "playwright-report",
    "test-results",
    "htmlcov",
    ".vscode",
    ".idea",
    ".claude",
    ".cursor",
    "dist",
    "build",
    "backups",
    "tmp",
}

EXCLUDED_FILES = {
    ".DS_Store",
    "Thumbs.db",
    ".coverage",
    "coverage.xml",
    ".env",
}

EXCLUDED_SUFFIXES = (
    ".pyc",
    ".pyo",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".crt",
    ".log",
    ".tar.gz",
    ".zip",
    ".egg-info",
    ".dump",
)

ALLOWED_ENV_TEMPLATES = {
    ".env.example",
    ".env.production.example",
    ".env.test.example",
}


def is_excluded_name(name: str) -> bool:
    if name in EXCLUDED_FILES:
        return True
    if name.endswith(EXCLUDED_SUFFIXES):
        return True
    if name.startswith(".env.") and name not in ALLOWED_ENV_TEMPLATES:
        return True
    return False


files_to_package: list[tuple[Path, str]] = []
prefix = repo_root.name

for root, dirs, files in os.walk(repo_root, topdown=True):
    root_path = Path(root).resolve()

    kept_dirs = []
    for d in sorted(dirs):
        if d in EXCLUDED_DIRS or d.endswith(".egg-info"):
            continue
        candidate = (root_path / d).resolve()
        # Never recurse into the output directory if inside repo_root
        if candidate == out_dir or out_dir in candidate.parents:
            if candidate == out_dir:
                continue
        kept_dirs.append(d)
    dirs[:] = kept_dirs

    for fname in sorted(files):
        if is_excluded_name(fname):
            continue
        full_path = (root_path / fname).resolve()
        if full_path in (tar_path.resolve(), zip_path.resolve()):
            continue
        if full_path.is_symlink():
            continue
        rel = full_path.relative_to(repo_root).as_posix()
        files_to_package.append((full_path, f"{prefix}/{rel}"))


# Deterministic build timestamps / sorting
tar_path_tmp = tar_path.with_suffix(".tar.gz.tmp")
zip_path_tmp = zip_path.with_suffix(".zip.tmp")

with tarfile.open(tar_path_tmp, "w:gz") as tf:
    for full_path, arcname in files_to_package:
        ti = tf.gettarinfo(str(full_path), arcname=arcname)
        ti.mode = stat.S_IMODE(full_path.stat().st_mode)
        with open(full_path, "rb") as fh:
            tf.addfile(ti, fh)

with zipfile.ZipFile(zip_path_tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for full_path, arcname in files_to_package:
        zf.write(full_path, arcname=arcname)

tar_path_tmp.replace(tar_path)
zip_path_tmp.replace(zip_path)


def verify_entries(entries: list[str], archive_label: str) -> None:
    entry_set = set(entries)
    required_suffixes = [
        f"{prefix}/.env.example",
        f"{prefix}/apps/api/pyproject.toml",
        f"{prefix}/apps/api/app/main.py",
        f"{prefix}/apps/api/migrations/env.py",
        f"{prefix}/apps/web/package.json",
        f"{prefix}/apps/web/package-lock.json",
        f"{prefix}/packages/python-sdk/pyproject.toml",
        f"{prefix}/docker-compose.yml",
        f"{prefix}/README.md",
        f"{prefix}/docs/screenshots/01-login.png",
    ]
    for req in required_suffixes:
        if req not in entry_set:
            raise SystemExit(f"ARCHIVE VERIFICATION FAILED ({archive_label}): missing {req}")

    for entry in entries:
        parts = entry.split("/")
        for part in parts:
            if part in EXCLUDED_DIRS or part in EXCLUDED_FILES or part.endswith(".egg-info"):
                raise SystemExit(
                    f"ARCHIVE VERIFICATION FAILED ({archive_label}): forbidden entry {entry}"
                )
            if part.startswith(".env.") and part not in ALLOWED_ENV_TEMPLATES:
                raise SystemExit(
                    f"ARCHIVE VERIFICATION FAILED ({archive_label}): secret env file {entry}"
                )
        if entry.endswith((".pyc", ".pyo", ".pem", ".key", ".zip", ".tar.gz")):
            raise SystemExit(
                f"ARCHIVE VERIFICATION FAILED ({archive_label}): forbidden artifact {entry}"
            )


with tarfile.open(tar_path, "r:gz") as tf:
    tar_entries = [m.name for m in tf.getmembers() if m.isfile()]
verify_entries(tar_entries, "tar.gz")

with zipfile.ZipFile(zip_path, "r") as zf:
    zip_entries = zf.namelist()
verify_entries(zip_entries, "zip")

print(f"Created clean source archive: {tar_path} ({len(tar_entries)} files)")
print(f"Created clean source ZIP: {zip_path} ({len(zip_entries)} files)")
PY
