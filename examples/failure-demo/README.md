# Deterministic Failure Demonstration (`examples/failure-demo`)

Exercises seven controlled failure scenarios (`provenance=failure_demo`) via test doubles:
1. Provider timeout (`ReadTimeout`)
2. Authentication failure (HTTP `401`, zero retries)
3. Rate-limit exhaustion (HTTP `429` with retry)
4. Tool exception
5. Retrieval backend failure
6. Interrupted SSE stream (`StreamInterrupted`)
7. Invalid provider payload schema (`InvalidProviderResponse`)

```bash
export ARP_BASE_URL=http://127.0.0.1:8000
export ARP_API_KEY=<your-project-api-key>
python examples/failure-demo/main.py
```
