"""LangChain automatic tracing integration."""

from __future__ import annotations

try:
    from langchain_core.callbacks import BaseCallbackHandler
except ImportError:  # optional integration; langchain-core not installed
    BaseCallbackHandler = object  # type: ignore[assignment,misc]

from agent_reliability import Client, Trace


class LangChainTracingHandler(BaseCallbackHandler):
    """Captures LLM calls and chain events."""

    def __init__(
        self, client: Client | None = None, project_id: str | None = None, name: str = "workflow"
    ):
        self.client = client or Client(api_key="", base_url="http://localhost:8000")
        self.project_id = project_id
        self.name = name
        self._trace: Trace | None = None
        self._span = None

    def _start(self):
        if self.client:
            self._trace = self.client.trace(name=self.name, provenance="langchain_instrumentation")

    def _end(self):
        if self._trace:
            self._trace.finalize()
            t = self._trace
            self._trace = None
            return t

    def on_llm_start(self, prompt: str = "", **kwargs):
        self._start()
        if self._span:
            self._span.set_attribute("langchain.prompt", prompt[:500])

    def on_llm_end(self, response: str = "", **kwargs):
        if self._span:
            self._span.set_attribute("langchain.output", response[:500])
            self._span = None

    def on_llm_error(self, error: str = "", **kwargs):
        if self._span:
            self._span.set_error(error_type="llm_error", sanitized_error=error[:500])
            self._span = None
