# Streaming LLM Telemetry and Cost Provenance

Streaming chat completions expose time-to-first-token (TTFT) directly from the delay between request dispatch and the first non-empty content delta. Cost estimates must pair provider-reported token usage with a versioned model price table, returning unknown rather than zero when a provider omits usage or runs an unrecognized model identifier.
