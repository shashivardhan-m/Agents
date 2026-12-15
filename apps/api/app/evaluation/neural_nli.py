"""Neural NLI backend using Hugging Face transformers.

Implements a genuine neural NLI classifier using pretrained models
such as DeBERTa-based MNLI models. Supports CPU, Apple Silicon MPS,
and CUDA inference with batched processing, lazy loading, and
configurable resource limits.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from typing import Any

from app.evaluation.nli import NLIEngine, NLIResult
from app.evaluation.text import token_overlap

logger = logging.getLogger(__name__)

# Model configuration
DEFAULT_MODEL_ID = "cross-encoder/nli-deberta-v3-small"
DEFAULT_REVISION = "fa2804872c3b4bd748f38c0185cc85775361e735"
# Label mapping for cross-encoder NLI models: 0=contradiction, 1=entailment, 2=neutral
NLI_LABEL_MAP = {0: "contradiction", 1: "entailment", 2: "neutral"}

# Global model cache for reuse across requests
_model_cache: dict[str, NeuralNLIEngine] = {}
_model_cache_lock = threading.Lock()


@dataclass
class NeuralNLIConfig:
    """Configuration for neural NLI engine."""

    model_id: str = DEFAULT_MODEL_ID
    revision: str = DEFAULT_REVISION
    device: str | None = None  # auto-detect if None: cuda > mps > cpu
    batch_size: int = 8
    max_length: int = 512
    max_premise_chars: int = 8000  # chunk long premises
    chunk_overlap: int = 200
    inference_timeout_seconds: float = 30.0
    use_fast_tokenizer: bool = True
    torch_dtype: str = "auto"  # auto, float16, float32, bfloat16
    low_cpu_mem_usage: bool = True

    def __post_init__(self):
        if self.batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        if self.max_length < 64:
            raise ValueError("max_length must be >= 64")
        if self.max_premise_chars < 512:
            raise ValueError("max_premise_chars must be >= 512")
        if self.inference_timeout_seconds <= 0:
            raise ValueError("inference_timeout_seconds must be > 0")


@dataclass
class ModelInfo:
    """Model identity and version information."""

    model_id: str
    revision: str
    evaluator_version: str = "neural-nli-v1"
    device: str = ""
    torch_version: str = ""
    transformers_version: str = ""
    loaded_at: float = field(default_factory=time.time)


class NeuralNLIEngine:
    """Neural NLI engine using Hugging Face transformers.

    Supports DeBERTa-based MNLI models with CPU/MPS/CUDA inference,
    batched processing, lazy loading, and configurable chunking for
    long evidence documents.
    """

    name = "neural-nli-v1"

    def __init__(self, config: NeuralNLIConfig | None = None):
        self.config = config or NeuralNLIConfig()
        self._model = None
        self._tokenizer = None
        self._device = None
        self._model_info: ModelInfo | None = None
        self._load_lock = threading.Lock()
        self._loaded = False

    def _detect_device(self) -> str:
        """Auto-detect best available device: cuda > mps > cpu."""
        try:
            import torch

            if torch.cuda.is_available():
                return "cuda"
            if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                return "mps"
        except Exception:
            pass
        return "cpu"

    def _get_torch_dtype(self) -> Any:
        """Resolve torch dtype from config."""
        import torch

        dtype_map = {
            "float16": torch.float16,
            "float32": torch.float32,
            "bfloat16": torch.bfloat16,
        }
        if self.config.torch_dtype == "auto":
            if self._device == "cuda":
                return torch.float16
            return torch.float32
        return dtype_map.get(self.config.torch_dtype, torch.float32)

    def _load_model(self) -> None:
        """Load model and tokenizer lazily with thread safety."""
        with self._load_lock:
            if self._loaded:
                return

            try:
                import torch
                from transformers import AutoModelForSequenceClassification, AutoTokenizer

                self._device = self.config.device or self._detect_device()
                logger.info(
                    f"Loading neural NLI model on {self._device}: "
                    f"{self.config.model_id}@{self.config.revision}"
                )

                dtype = self._get_torch_dtype()

                self._tokenizer = AutoTokenizer.from_pretrained(
                    self.config.model_id,
                    revision=self.config.revision,
                    use_fast=self.config.use_fast_tokenizer,
                )

                self._model = AutoModelForSequenceClassification.from_pretrained(
                    self.config.model_id,
                    revision=self.config.revision,
                    dtype=dtype,
                    low_cpu_mem_usage=self.config.low_cpu_mem_usage,
                )
                self._model.to(self._device)
                self._model.eval()

                # Record model info
                import transformers

                self._model_info = ModelInfo(
                    model_id=self.config.model_id,
                    revision=self.config.revision,
                    device=self._device,
                    torch_version=torch.__version__,
                    transformers_version=transformers.__version__,
                )

                self._loaded = True
                logger.info(f"Neural NLI model loaded successfully on {self._device}")

            except ImportError as e:
                raise RuntimeError(
                    "Neural NLI dependencies not installed. "
                    "Install with: pip install 'agent-reliability-platform-api[neural]'"
                ) from e
            except Exception as e:
                logger.error(f"Failed to load neural NLI model: {e}")
                raise RuntimeError(f"Failed to load neural NLI model: {e}") from e

    def _ensure_loaded(self) -> None:
        """Ensure model is loaded, raising if unavailable."""
        if not self._loaded:
            self._load_model()
        if self._model is None or self._tokenizer is None:
            raise RuntimeError("Neural NLI model failed to load")

    def _chunk_premise(self, premise: str) -> list[str]:
        """Split long premise into overlapping chunks."""
        max_chars = self.config.max_premise_chars
        overlap = self.config.chunk_overlap

        if len(premise) <= max_chars:
            return [premise]

        chunks = []
        start = 0
        while start < len(premise):
            end = min(start + max_chars, len(premise))
            # Try to break at sentence boundary
            if end < len(premise):
                # Look for sentence end within last 200 chars
                search_start = max(start + max_chars - 200, start)
                for i in range(end - 1, search_start - 1, -1):
                    if premise[i] in ".!?":
                        end = i + 1
                        break
            chunks.append(premise[start:end])
            if end >= len(premise):
                break
            start = end - overlap
            if start < 0:
                start = 0
        return chunks

    def _prepare_batch(self, premises: list[str], hypotheses: list[str]) -> dict[str, Any]:
        """Tokenize a batch of premise-hypothesis pairs."""
        return self._tokenizer(
            list(premises),
            list(hypotheses),
            padding=True,
            truncation=True,
            max_length=self.config.max_length,
            return_tensors="pt",
        )

    def _infer_batch(self, premises: list[str], hypotheses: list[str]) -> list[NLIResult]:
        """Run batched inference on premise-hypothesis pairs."""
        import torch

        self._ensure_loaded()

        if not premises or not hypotheses:
            return []

        if len(premises) != len(hypotheses):
            raise ValueError("premises and hypotheses must have same length")

        # Tokenize
        inputs = self._prepare_batch(premises, hypotheses)
        inputs = {k: v.to(self._device) for k, v in inputs.items()}

        # Inference with enforced timeout
        def _forward():
            with torch.no_grad():
                outputs = self._model(**inputs)
                return torch.softmax(outputs.logits, dim=-1).cpu().numpy()

        start_time = time.monotonic()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_forward)
            try:
                probs = future.result(timeout=self.config.inference_timeout_seconds)
            except FuturesTimeoutError as exc:
                raise TimeoutError(
                    f"Neural NLI inference timed out after {self.config.inference_timeout_seconds}s"
                ) from exc

        elapsed = time.monotonic() - start_time
        try:
            from app.core.metrics import NEURAL_INFERENCE_DURATION_SECONDS

            NEURAL_INFERENCE_DURATION_SECONDS.labels(
                model_id=self.config.model_id,
                device=str(self._device or "cpu"),
            ).observe(elapsed)
        except Exception:
            pass

        results = []
        for i, (premise, hypothesis) in enumerate(zip(premises, hypotheses, strict=True)):
            row_probs = [float(probs[i, j]) for j in range(probs.shape[1])]
            prob_dict = {NLI_LABEL_MAP[j]: row_probs[j] for j in range(len(row_probs))}
            # Determine label from probabilities
            label_idx = max(range(len(row_probs)), key=row_probs.__getitem__)
            label = NLI_LABEL_MAP[label_idx]

            # Compute overlap for compatibility with lexical features
            overlap = token_overlap(premise, hypothesis)

            results.append(
                NLIResult(
                    label=label,
                    scores=prob_dict,
                    premise=premise,
                    hypothesis=hypothesis,
                    overlap_f1=overlap.f1,
                    features={
                        "model_id": self.config.model_id,
                        "revision": self.config.revision,
                        "device": self._device,
                        "inference_time_ms": round(elapsed * 1000 / len(premises), 2),
                        "batch_size": len(premises),
                    },
                )
            )

        return results

    def infer(self, premise: str, hypothesis: str) -> NLIResult:
        """Run inference on a single premise-hypothesis pair.

        For long premises, chunks the premise and returns the strongest result
        (entailment > contradiction > neutral).
        """
        if not hypothesis or not hypothesis.strip():
            return NLIResult(
                "neutral",
                {"entailment": 0.0, "neutral": 1.0, "contradiction": 0.0},
                premise or "",
                hypothesis or "",
                0.0,
                {"reason": "empty_hypothesis"},
            )
        if not premise or not premise.strip():
            return NLIResult(
                "neutral",
                {"entailment": 0.0, "neutral": 1.0, "contradiction": 0.0},
                premise or "",
                hypothesis or "",
                0.0,
                {"reason": "empty_premise"},
            )

        # Chunk long premise
        premise_chunks = self._chunk_premise(premise)

        if len(premise_chunks) == 1:
            return self._infer_batch([premise], [hypothesis])[0]

        # Run inference on all chunks
        results = self._infer_batch(premise_chunks, [hypothesis] * len(premise_chunks))

        # Select strongest result: entailment > contradiction > neutral
        rank = {"entailment": 3, "contradiction": 2, "neutral": 1}
        best = results[0]
        for res in results[1:]:
            if rank[res.label] > rank[best.label]:
                best = res
            elif res.label == best.label == "entailment" and res.entailment > best.entailment:
                best = res
            elif (
                res.label == best.label == "contradiction"
                and res.contradiction > best.contradiction
            ):
                best = res

        # Aggregate features
        best.features["num_chunks"] = len(premise_chunks)
        best.features["chunked"] = True
        return best

    def infer_batch(self, premises: list[str], hypotheses: list[str]) -> list[NLIResult]:
        """Run chunked batched inference on multiple premise-hypothesis pairs."""
        if not premises or not hypotheses:
            return []
        if len(premises) != len(hypotheses):
            raise ValueError("premises and hypotheses must have same length")
        bs = max(1, self.config.batch_size)
        if len(premises) <= bs:
            return self._infer_batch(premises, hypotheses)
        out: list[NLIResult] = []
        for i in range(0, len(premises), bs):
            out.extend(self._infer_batch(premises[i : i + bs], hypotheses[i : i + bs]))
        return out

    def get_model_info(self) -> ModelInfo | None:
        """Return model identity and version information."""
        self._ensure_loaded()
        return self._model_info

    def health_check(self) -> dict[str, Any]:
        """Return health and capability information."""
        return {
            "backend": self.name,
            "available": self._loaded or self._check_dependencies(),
            "model_id": self.config.model_id,
            "revision": self.config.revision,
            "device": self._device or self._detect_device(),
            "batch_size": self.config.batch_size,
            "max_length": self.config.max_length,
            "loaded": self._loaded,
            "model_info": self._model_info.__dict__ if self._model_info else None,
        }

    def _check_dependencies(self) -> bool:
        """Check if neural dependencies are installed."""
        try:
            import torch  # noqa: F401  (probe: presence is the check)
            import transformers  # noqa: F401

            return True
        except ImportError:
            return False

    def unload(self) -> None:
        """Unload model to free memory."""
        with self._load_lock:
            if self._model is not None:
                del self._model
                self._model = None
            if self._tokenizer is not None:
                del self._tokenizer
                self._tokenizer = None
            self._loaded = False
            self._model_info = None
            # Force garbage collection
            import gc

            gc.collect()
            if self._device == "cuda":
                try:
                    import torch

                    torch.cuda.empty_cache()
                except Exception:
                    pass


def get_neural_nli_engine(config: NeuralNLIConfig | None = None) -> NeuralNLIEngine:
    """Get or create a cached neural NLI engine instance.

    Uses a global cache keyed by model_id:revision:device to reuse
    loaded models across requests.
    """
    cfg = config or NeuralNLIConfig()
    cache_key = f"{cfg.model_id}:{cfg.revision}:{cfg.device or 'auto'}"

    with _model_cache_lock:
        if cache_key not in _model_cache:
            _model_cache[cache_key] = NeuralNLIEngine(config)
        return _model_cache[cache_key]


def clear_neural_nli_cache() -> None:
    """Clear the global neural NLI engine cache."""
    with _model_cache_lock:
        for engine in _model_cache.values():
            engine.unload()
        _model_cache.clear()


# Backend selection function
def get_nli_engine(backend: str = "lexical", config: NeuralNLIConfig | None = None) -> NLIEngine:
    """Get an NLI engine by backend name.

    Args:
        backend: One of "lexical", "neural", "llm_judge"
        config: Optional configuration for neural backend

    Returns:
        NLIEngine instance

    Raises:
        ValueError: If backend is unknown or neural dependencies missing
    """
    from app.evaluation.nli import default_nli_engine

    if backend == "lexical":
        return default_nli_engine
    elif backend == "neural":
        return get_neural_nli_engine(config)
    elif backend == "llm_judge":
        raise NotImplementedError("LLM judge backend not yet implemented")
    else:
        raise ValueError(f"Unknown NLI backend: {backend}. Available: lexical, neural, llm_judge")


__all__ = [
    "NeuralNLIConfig",
    "NeuralNLIEngine",
    "ModelInfo",
    "get_neural_nli_engine",
    "clear_neural_nli_cache",
    "get_nli_engine",
    "DEFAULT_MODEL_ID",
    "DEFAULT_REVISION",
]
