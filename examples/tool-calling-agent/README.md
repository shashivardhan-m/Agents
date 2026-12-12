# Tool-Calling Agent Example (`examples/tool-calling-agent`)

Demonstrates explicit tool allowlisting (`calculator`, `structured_query`, `doc_lookup`, `kb_search`), safe AST arithmetic without shell or `eval()`, sensitive argument redaction, tool error recovery across retries, and full nested `agent` -> `llm` -> `tool` tracing.

```bash
python examples/tool-calling-agent/main.py --local-fixture
```
