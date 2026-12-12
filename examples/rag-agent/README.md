# Real RAG Agent Example (`examples/rag-agent`)

Demonstrates document ingestion, chunking, hybrid TF-IDF + lexical retrieval, evidence citation, real provider generation, and hierarchical ARP tracing (`agent` -> `custom` -> `retrieval` -> `llm`).

## Run With a Real Provider

```bash
export ARP_BASE_URL=http://127.0.0.1:8000
export ARP_API_KEY=<your-project-api-key>
export LLM_PROVIDER=groq
export LLM_API_KEY=<your-provider-api-key>
export LLM_MODEL=llama-3.3-70b-versatile

python examples/rag-agent/main.py --question "How does worker fencing prevent stale writes?"
```

## Run Deterministic Integration Fixture (No Paid LLM Key Needed)

```bash
python examples/rag-agent/main.py --local-fixture
```
