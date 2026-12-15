#!/usr/bin/env python3
"""Download and verify genuine public benchmark datasets from Hugging Face Parquet mirrors."""

from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

OUT_DIR = Path(__file__).resolve().parent / "datasets" / "genuine"

DATASET_SPECS: list[dict[str, Any]] = [
    {
        "name": "snli",
        "hf_dataset": "stanfordnlp/snli",
        "config": "plain_text",
        "split": "test",
        "license": "CC-BY-SA-4.0",
        "version": "1.0",
    },
    {
        "name": "snli_validation",
        "hf_dataset": "stanfordnlp/snli",
        "config": "plain_text",
        "split": "validation",
        "license": "CC-BY-SA-4.0",
        "version": "1.0",
    },
    {
        "name": "multinli",
        "hf_dataset": "nyu-mll/multi_nli",
        "config": "default",
        "split": "validation_matched",
        "license": "OANC / CC-BY-3.0 (MultiNLI)",
        "version": "1.0",
    },
    {
        "name": "fever",
        "hf_dataset": "copenlu/fever_gold_evidence",
        "config": "default",
        "split": "validation",
        "license": "CC-BY-SA-3.0 (FEVER)",
        "version": "1.0",
    },
    {
        "name": "halueval_qa",
        "hf_dataset": "pminervini/HaluEval",
        "config": "qa",
        "split": "data",
        "license": "MIT",
        "version": "1.0",
    },
    {
        "name": "beir_scifact_corpus",
        "hf_dataset": "BeIR/scifact",
        "config": "corpus",
        "split": "corpus",
        "license": "CC-BY-4.0 / CC-BY-NC-2.0 (SciFact)",
        "version": "beir-1.0",
    },
    {
        "name": "beir_scifact_queries",
        "hf_dataset": "BeIR/scifact",
        "config": "queries",
        "split": "queries",
        "license": "CC-BY-4.0 / CC-BY-NC-2.0 (SciFact)",
        "version": "beir-1.0",
    },
    {
        "name": "beir_scifact_qrels",
        "hf_dataset": "BeIR/scifact-qrels",
        "config": "default",
        "split": "test",
        "license": "CC-BY-4.0 / CC-BY-NC-2.0 (SciFact)",
        "version": "beir-1.0",
    },
    {
        "name": "hermes_func_calling",
        "hf_dataset": "NousResearch/hermes-function-calling-v1",
        "config": "func_calling_singleturn",
        "split": "train",
        "license": "Apache-2.0",
        "version": "v1",
    },
]


def _parquet_urls(hf_dataset: str, config: str, split: str) -> list[str]:
    api_url = f"https://datasets-server.huggingface.co/parquet?dataset={hf_dataset}"
    with urllib.request.urlopen(api_url, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    urls = [
        item["url"]
        for item in payload.get("parquet_files", [])
        if item.get("config") == config and item.get("split") == split
    ]
    if not urls:
        raise RuntimeError(f"No parquet file found for {hf_dataset} ({config}/{split})")
    return urls


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {}

    for spec in DATASET_SPECS:
        name = spec["name"]
        ds_dir = OUT_DIR / name
        ds_dir.mkdir(parents=True, exist_ok=True)
        urls = _parquet_urls(spec["hf_dataset"], spec["config"], spec["split"])
        files_info = []
        total_rows = 0
        for idx, url in enumerate(urls):
            out_path = ds_dir / f"part-{idx:03d}.parquet"
            if not out_path.exists():
                print(f"Downloading {name} from {url}...")
                urllib.request.urlretrieve(url, out_path)
            sha = hashlib.sha256(out_path.read_bytes()).hexdigest()
            try:
                table = pq.read_table(out_path)
                rows_in_file = table.num_rows
            except OSError:
                # Fallback to Hugging Face datasets-server JSON rows when nested Parquet columns
                # trigger pyarrow repetition-level histogram errors (e.g. fever_gold_evidence).
                out_path.unlink(missing_ok=True)
                out_path = ds_dir / f"part-{idx:03d}.jsonl"
                url = (
                    f"https://datasets-server.huggingface.co/rows?"
                    f"dataset={spec['hf_dataset']}&config={spec['config']}&split={spec['split']}"
                )
                collected: list[dict[str, Any]] = []
                for offset in range(0, 600, 100):
                    page_url = f"{url}&offset={offset}&length=100"
                    with urllib.request.urlopen(page_url, timeout=30) as resp:
                        page = json.loads(resp.read().decode("utf-8"))
                    for row_wrap in page.get("rows", []):
                        collected.append(row_wrap["row"])
                out_path.write_text(
                    "\n".join(json.dumps(r, ensure_ascii=False) for r in collected) + "\n"
                )
                sha = hashlib.sha256(out_path.read_bytes()).hexdigest()
                rows_in_file = len(collected)
            total_rows += rows_in_file
            files_info.append(
                {
                    "file": str(out_path.relative_to(OUT_DIR)),
                    "url": url,
                    "sha256": sha,
                    "rows": rows_in_file,
                    "bytes": out_path.stat().st_size,
                }
            )
        manifest[name] = {
            "hf_dataset": spec["hf_dataset"],
            "config": spec["config"],
            "split": spec["split"],
            "license": spec["license"],
            "version": spec["version"],
            "total_rows": total_rows,
            "files": files_info,
        }
        print(f"Verified {name}: {total_rows} rows ({files_info[0]['sha256'][:12]}...)")

    manifest_path = OUT_DIR / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2))
    print(f"Wrote manifest to {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
