"""LangChain automatic tracing integration."""

from __future__ import annotations

from typing import Any

try:
    from langchain_core.callbacks import BaseCallbackHandler
except ImportError:  # optional integration; langchain-core not installed
    BaseCallbackHandler = object  # type: ignore[assignment,misc]

from agent_reliability import Client, Span, Trace


class LangChainTracingHandler(BaseCallbackHandler):
    """Captures LangChain chain, LLM, and tool lifecycle callbacks as ARP traces/spans."""

    def __init__(
        self,
        client: Client | None = None,
        project_id: str | None = None,
        name: str = "langchain-workflow",
        environment: str = "development",
    ):
        if BaseCallbackHandler is not object:
            super().__init__()
        self.client = client or Client(api_key="", base_url="http://localhost:8000")
        self.project_id = project_id
        self.name = name
        self.environment = environment
        self._trace: Trace | None = None
        self._root_entered = False
        self._span_stack: list[Span] = []

    def _ensure_trace(self) -> Trace:
        if self._trace is None:
            self._trace = self.client.trace(
                name=self.name,
                environment=self.environment,
                provenance="user_submitted",
                metadata={"instrumentation": "langchain"},
            )
            self._trace.__enter__()
            self._root_entered = True
        return self._trace

    def _push_span(self, name: str, span_type: str, attrs: dict[str, Any] | None = None) -> Span:
        self._ensure_trace()
        sp = self.client.span(name, span_type=span_type)
        sp.__enter__()
        if attrs:
            for k, v in attrs.items():
                if v is not None:
                    sp.set_attribute(k, v)
        self._span_stack.append(sp)
        return sp

    def _pop_span(
        self,
        *,
        error: BaseException | str | None = None,
        attrs: dict[str, Any] | None = None,
    ) -> None:
        if self._span_stack:
            sp = self._span_stack.pop()
            if attrs:
                for k, v in attrs.items():
                    if v is not None:
                        sp.set_attribute(k, v)
            if error is not None:
                err_exc = error if isinstance(error, BaseException) else RuntimeError(str(error))
                sp.__exit__(type(err_exc), err_exc, None)
            else:
                sp.__exit__(None, None, None)

        if not self._span_stack and self._trace is not None and self._root_entered:
            tr = self._trace
            self._trace = None
            self._root_entered = False
            if error is not None:
                err_exc = error if isinstance(error, BaseException) else RuntimeError(str(error))
                tr.__exit__(type(err_exc), err_exc, None)
            else:
                tr.__exit__(None, None, None)

    def on_chain_start(
        self,
        serialized: dict[str, Any] | None = None,
        inputs: dict[str, Any] | Any = None,
        **kwargs: Any,
    ) -> None:
        chain_name = (serialized or {}).get("name") or (serialized or {}).get("id") or ["chain"]
        if isinstance(chain_name, list):
            chain_name = str(chain_name[-1]) if chain_name else "chain"
        self._push_span(
            str(chain_name),
            "chain",
            {"langchain.inputs": str(inputs)[:500] if inputs is not None else None},
        )

    def on_chain_end(self, outputs: Any = None, **kwargs: Any) -> None:
        out_str = str(outputs)[:500] if outputs is not None else None
        self._pop_span(attrs={"langchain.outputs": out_str})

    def on_chain_error(self, error: BaseException | str, **kwargs: Any) -> None:
        self._pop_span(error=error)

    def on_llm_start(
        self,
        serialized: dict[str, Any] | None = None,
        prompts: list[str] | None = None,
        prompt: str = "",
        **kwargs: Any,
    ) -> None:
        prompt_text = (prompts[0] if prompts else prompt) or ""
        s_data = serialized or {}
        model_name = (s_data.get("kwargs") or {}).get("model_name") or s_data.get("name")
        attrs = {"langchain.prompt": str(prompt_text)[:500]}
        if model_name:
            attrs["model"] = str(model_name)
        self._push_span(str(model_name or "llm"), "llm", attrs)

    def on_llm_end(self, response: Any = None, **kwargs: Any) -> None:
        out_text = ""
        if isinstance(response, str):
            out_text = response
        elif hasattr(response, "generations") and response.generations:
            first_gen = response.generations[0]
            if first_gen and hasattr(first_gen[0], "text"):
                out_text = first_gen[0].text
        else:
            out_text = str(response or "")
        self._pop_span(attrs={"langchain.output": out_text[:500]})

    def on_llm_error(self, error: BaseException | str = "", **kwargs: Any) -> None:
        self._pop_span(error=error)

    def on_tool_start(
        self,
        serialized: dict[str, Any] | None = None,
        input_str: str = "",
        **kwargs: Any,
    ) -> None:
        tool_name = (serialized or {}).get("name") or "tool"
        self._push_span(str(tool_name), "tool", {"langchain.tool_input": str(input_str)[:500]})

    def on_tool_end(self, output: Any = "", **kwargs: Any) -> None:
        self._pop_span(attrs={"langchain.tool_output": str(output)[:500]})

    def on_tool_error(self, error: BaseException | str = "", **kwargs: Any) -> None:
        self._pop_span(error=error)
