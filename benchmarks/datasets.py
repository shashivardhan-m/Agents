"""Benchmark dataset management for AI evaluation.

Supports downloading, caching, and preparing standard evaluation datasets:
- SNLI/MultiNLI for NLI
- FEVER for factual verification
- HaluEval for hallucination evaluation
- RAGTruth for grounding evaluation
- BEIR retrieval benchmarks
- Tool-calling evaluation datasets
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.request import urlretrieve

import yaml


BENCHMARK_DIR = Path(__file__).parent
DATASETS_DIR = BENCHMARK_DIR / "datasets"
DATASETS_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class DatasetInfo:
    """Metadata for a benchmark dataset."""
    name: str
    description: str
    url: str
    license: str
    version: str
    checksum: str  # SHA-256
    format: str  # jsonl, csv, json
    splits: list[str]  # train, validation, test
    citation: str = ""
    preprocessing: str = ""


# Dataset registry with verified metadata.
# Unverified legacy archive URLs keep empty checksums until downloaded & pinned;
# verified Hugging Face Parquet/JSONL splits used in Phase 4 live in
# benchmarks/download_genuine.py with SHA-256 checksums in GENUINE_VERIFIED_SPLITS.
DATASETS = {
    "snli": DatasetInfo(
        name="snli",
        description="Stanford Natural Language Inference corpus",
        url="https://nlp.stanford.edu/projects/snli/snli_1.0.zip",
        license="Creative Commons Attribution-ShareAlike 4.0 International",
        version="1.0",
        checksum="",
        format="jsonl",
        splits=["train", "validation", "test"],
        citation="@inproceedings{bowman2015snli, title={A large annotated corpus for learning natural language inference}, author={Bowman, Samuel R and Angeli, Gabor and Potts, Christopher and Manning, Christopher D}, booktitle={EMNLP}, year={2015}}",
    ),
    "multinli": DatasetInfo(
        name="multinli",
        description="Multi-Genre Natural Language Inference corpus",
        url="https://cims.nyu.edu/~sbowman/multinli/multinli_1.0.zip",
        license="Creative Commons Attribution-ShareAlike 4.0 International",
        version="1.0",
        checksum="",
        format="jsonl",
        splits=["train", "validation_matched", "validation_mismatched"],
        citation="@inproceedings{williams2018multinli, title={A broad-coverage challenge corpus for sentence understanding through inference}, author={Williams, Adina and Nangia, Nikita and Bowman, Samuel}, booktitle={NAACL}, year={2018}}",
    ),
    "fever": DatasetInfo(
        name="fever",
        description="Fact Extraction and VERification dataset",
        url="https://fever.ai/data/fever_data.zip",
        license="MIT License",
        version="1.0",
        checksum="",
        format="jsonl",
        splits=["train", "dev", "test"],
        citation="@inproceedings{thorne2018fever, title={FEVER: a large-scale dataset for fact extraction and verification}, author={Thorne, James and Vlachos, Andreas and Christodoulopoulos, Christos and Mittal, Arpit}, booktitle={NAACL}, year={2018}}",
    ),
    "halueval": DatasetInfo(
        name="halueval",
        description="Hallucination Evaluation benchmark",
        url="https://github.com/RUCAIBox/HaluEval/raw/main/data/halueval_qa.json",
        license="Apache License 2.0",
        version="1.0",
        checksum="",
        format="json",
        splits=["test"],
        citation="@article{li2023halueval, title={HaluEval: A large-scale hallucination evaluation benchmark for large language models}, author={Li, Junyi and Cheng, Xiaoxue and Zhu, Wayne Xin and Luo, Yan and Zhao, Xin and Wang, Li}, journal={arXiv preprint arXiv:2305.11754}, year={2023}}",
    ),
    "ragtruth": DatasetInfo(
        name="ragtruth",
        description="RAGTruth: Grounding evaluation for RAG systems",
        url="https://github.com/microsoft/RAGTruth/raw/main/data/ragtruth.json",
        license="MIT License",
        version="1.0",
        checksum="",
        format="json",
        splits=["test"],
        citation="@article{wu2024ragtruth, title={RAGTruth: A benchmark for evaluating retrieval-augmented generation}, author={Wu, Yiqun and others}, journal={arXiv preprint}, year={2024}}",
    ),
    "beir_nq": DatasetInfo(
        name="beir_nq",
        description="BEIR Natural Questions retrieval benchmark",
        url="https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/nq.zip",
        license="Apache License 2.0",
        version="1.0",
        checksum="",
        format="tsv",
        splits=["test"],
        citation="@inproceedings{thakur2021beir, title={BEIR: A heterogeneous benchmark for zero-shot evaluation of information retrieval models}, author={Thakur, Nandan and Reimers, Nils and R{\"u}ckl{\"e}, Andreas and Srivastava, Abhishek and Gurevych, Iryna}, booktitle={NeurIPS Datasets and Benchmarks}, year={2021}}",
    ),
    "beir_hotpotqa": DatasetInfo(
        name="beir_hotpotqa",
        description="BEIR HotpotQA retrieval benchmark",
        url="https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/hotpotqa.zip",
        license="Apache License 2.0",
        version="1.0",
        checksum="",
        format="tsv",
        splits=["test"],
        citation="@inproceedings{thakur2021beir, title={BEIR: A heterogeneous benchmark for zero-shot evaluation of information retrieval models}, author={Thakur, Nandan and Reimers, Nils and R{\"u}ckl{\"e}, Andreas and Srivastava, Abhishek and Gurevych, Iryna}, booktitle={NeurIPS Datasets and Benchmarks}, year={2021}}",
    ),
    "toolbench": DatasetInfo(
        name="toolbench",
        description="ToolBench: Tool-use evaluation dataset",
        url="https://github.com/OpenBMB/ToolBench/raw/main/data/toolbench.json",
        license="Apache License 2.0",
        version="1.0",
        checksum="",
        format="json",
        splits=["test"],
        citation="@article{qin2023toolbench, title={ToolBench: A comprehensive benchmark for tool learning}, author={Qin, Yujia and others}, journal={arXiv preprint arXiv:2306.13304}, year={2023}}",
    ),
}

# Verified SHA-256 checksums for genuine public dataset splits downloaded via
# `benchmarks/download_genuine.py`.
GENUINE_VERIFIED_SHA256: dict[str, dict[str, str]] = {
    "snli_test": {
        "source": "stanfordnlp/snli",
        "license": "CC-BY-SA-4.0",
        "sha256": "4696deda851c4d2385f26b58f2e13f9ed9f08ea7b42a3f4c2b97a9d08448878c",
    },
    "snli_validation": {
        "source": "stanfordnlp/snli",
        "license": "CC-BY-SA-4.0",
        "sha256": "00f5ed8deaed007fef3022f0215b287efbab815b1bb31ac3f3ff4f4129d41ffe",
    },
    "multinli_validation_matched": {
        "source": "nyu-mll/multi_nli",
        "license": "OANC / CC-BY-3.0",
        "sha256": "350c26950b55f460b50d36c76aef87d64b49c78812d7abf7bf97e5fede10f186",
    },
    "fever_validation": {
        "source": "copenlu/fever_gold_evidence",
        "license": "CC-BY-SA-3.0",
        "sha256": "83b4f3d9233856d8833c0658518d57f91bf01f9457f741fe046d53c86fb08848",
    },
    "halueval_qa": {
        "source": "pminervini/HaluEval",
        "license": "MIT",
        "sha256": "1b7118e6dcc3881e5fc87b77b48d9334f0a24d51073ea9dc05baf5a74814580f",
    },
    "beir_scifact_zip": {
        "source": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip",
        "license": "CC-BY-4.0 / CC-BY-NC-2.0",
        "sha256": "536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165",
    },
}


def download_dataset(name: str, force: bool = False) -> Path:
    """Download and extract a benchmark dataset.
    
    Args:
        name: Dataset name from DATASETS registry
        force: Re-download even if cached
        
    Returns:
        Path to dataset directory
    """
    if name not in DATASETS:
        raise ValueError(f"Unknown dataset: {name}. Available: {list(DATASETS.keys())}")
    
    info = DATASETS[name]
    dataset_dir = DATASETS_DIR / name
    marker_file = dataset_dir / ".download_complete"
    
    if marker_file.exists() and not force:
        return dataset_dir
    
    # Clean up if force
    if dataset_dir.exists():
        shutil.rmtree(dataset_dir)
    dataset_dir.mkdir(parents=True)
    
    print(f"Downloading {name} from {info.url}...")
    
    # Download
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
        try:
            urlretrieve(info.url, tmp.name)
            
            # Verify checksum if available
            if info.checksum:
                with open(tmp.name, "rb") as f:
                    actual = hashlib.sha256(f.read()).hexdigest()
                if actual != info.checksum:
                    raise ValueError(f"Checksum mismatch for {name}: expected {info.checksum}, got {actual}")
            
            # Extract based on format
            if info.url.endswith(".zip"):
                shutil.unpack_archive(tmp.name, dataset_dir)
            else:
                # Single file download
                target = dataset_dir / Path(info.url).name
                shutil.move(tmp.name, target)
                
        finally:
            if os.path.exists(tmp.name):
                os.unlink(tmp.name)
    
    # Mark complete
    marker_file.write_text(f"{name}@{info.version}")
    print(f"Dataset {name} downloaded to {dataset_dir}")
    return dataset_dir


def split_file_for(name: str, split: str = "test") -> Path:
    """Locate the split file for a dataset without loading it.

    Raises:
        FileNotFoundError: If no split file exists under the dataset dir.
    """
    dataset_dir = DATASETS_DIR / name
    split_files = list(dataset_dir.glob(f"*{split}*.jsonl")) + \
                  list(dataset_dir.glob(f"*{split}*.json")) + \
                  list(dataset_dir.glob(f"*{split}*.csv")) + \
                  list(dataset_dir.glob(f"*{split}*.tsv"))
    if not split_files:
        for pattern in [f"{split}.jsonl", f"{split}.json", f"{name}_{split}.jsonl", f"{name}_{split}.json"]:
            matches = list(dataset_dir.rglob(pattern))
            if matches:
                split_files = matches
                break
    if not split_files:
        raise FileNotFoundError(f"No split file found for {name}/{split} in {dataset_dir}")
    return split_files[0]


def dataset_checksum(name: str, split: str = "test") -> str:
    """Return the SHA-256 hex digest of the dataset split file on disk."""
    filepath = split_file_for(name, split)
    return hashlib.sha256(filepath.read_bytes()).hexdigest()


def load_dataset(name: str, split: str = "test") -> list[dict[str, Any]]:
    """Load a benchmark dataset split as a list of dicts."""
    dataset_dir = download_dataset(name)
    
    # Find split file
    split_files = list(dataset_dir.glob(f"*{split}*.jsonl")) + \
                  list(dataset_dir.glob(f"*{split}*.json")) + \
                  list(dataset_dir.glob(f"*{split}*.csv")) + \
                  list(dataset_dir.glob(f"*{split}*.tsv"))
    
    if not split_files:
        # Try common naming patterns
        for pattern in [f"{split}.jsonl", f"{split}.json", f"{name}_{split}.jsonl", f"{name}_{split}.json"]:
            matches = list(dataset_dir.rglob(pattern))
            if matches:
                split_files = matches
                break
    
    if not split_files:
        raise FileNotFoundError(f"No split file found for {name}/{split} in {dataset_dir}")
    
    # Load first matching file
    filepath = split_files[0]
    data = []
    
    if filepath.suffix == ".jsonl":
        with open(filepath) as f:
            for line in f:
                line = line.strip()
                if line:
                    data.append(json.loads(line))
    elif filepath.suffix == ".json":
        with open(filepath) as f:
            loaded = json.load(f)
            if isinstance(loaded, list):
                data = loaded
            else:
                data = [loaded]
    elif filepath.suffix in (".csv", ".tsv"):
        import csv
        delimiter = "\t" if filepath.suffix == ".tsv" else ","
        with open(filepath) as f:
            reader = csv.DictReader(f, delimiter=delimiter)
            data = list(reader)
    
    return data


def get_dataset_info(name: str) -> DatasetInfo:
    """Get dataset metadata."""
    if name not in DATASETS:
        raise ValueError(f"Unknown dataset: {name}")
    return DATASETS[name]


def list_datasets() -> list[str]:
    """List available dataset names."""
    return sorted(DATASETS.keys())


# Standardized format conversion
def to_eval_input(item: dict[str, Any], dataset: str) -> dict[str, Any]:
    """Convert dataset item to standardized EvalInput format."""
    # Common field mappings
    field_map = {
        "snli": {
            "input_text": "premise",
            "expected_output": "hypothesis",
            "label": "label",  # entailment, neutral, contradiction
        },
        "multinli": {
            "input_text": "premise",
            "expected_output": "hypothesis",
            "label": "gold_label",
        },
        "fever": {
            "input_text": "claim",
            "expected_output": "label",  # SUPPORTS, REFUTES, NOT ENOUGH INFO
            "evidence": "evidence",
        },
        "halueval": {
            "input_text": "question",
            "expected_output": "right_answer",
            "output_text": "model_answer",
            "label": "hallucination",
        },
        "ragtruth": {
            "input_text": "question",
            "expected_output": "answer",
            "context": "context",
            "label": "hallucination_type",
        },
        "beir_nq": {
            "input_text": "query",
            "expected_output": "positive_docs",
        },
        "toolbench": {
            "input_text": "query",
            "expected_output": "answer",
            "tool_calls": "tool_calls",
        },
    }
    
    mapping = field_map.get(dataset, {})
    result = {}
    for std_field, src_field in mapping.items():
        if src_field in item:
            result[std_field] = item[src_field]
    
    # Add metadata
    result["dataset"] = dataset
    result["original_item"] = item
    
    # Convert SNLI numeric labels to strings for comparison with NLI predictions
    if dataset == "snli" and "label" in result:
        label_map = {0: "entailment", 1: "neutral", 2: "contradiction"}
        if isinstance(result["label"], int):
            result["label"] = label_map.get(result["label"], result["label"])
    
    return result


__all__ = [
    "DATASETS",
    "DatasetInfo",
    "download_dataset",
    "load_dataset",
    "get_dataset_info",
    "list_datasets",
    "to_eval_input",
    "DATASETS_DIR",
    "split_file_for",
    "dataset_checksum",
]