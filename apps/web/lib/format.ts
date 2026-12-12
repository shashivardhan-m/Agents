export function formatDurationMs(durationMs: number | null | undefined): string {
  if (durationMs === null || durationMs === undefined || Number.isNaN(durationMs)) {
    return '—';
  }
  if (durationMs < 1) {
    return `${durationMs.toFixed(2)} ms`;
  }
  if (durationMs < 1000) {
    return `${Math.round(durationMs)} ms`;
  }
  return `${(durationMs / 1000).toFixed(2)} s`;
}

export function formatTokens(tokens: number | null | undefined): string {
  if (tokens === null || tokens === undefined) {
    return '—';
  }
  return new Intl.NumberFormat('en-US').format(tokens);
}

export function formatCurrencyAmount(amount: number, currency: string): string {
  try {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: currency || 'USD',
      minimumFractionDigits: amount > 0 && amount < 0.01 ? 4 : 2,
      maximumFractionDigits: 4,
    }).format(amount);
  } catch {
    return `${amount.toFixed(4)} ${currency}`;
  }
}

export function formatCostByCurrency(
  costByCurrency: Record<string, number> | undefined,
  knownCostSpans?: number,
): string {
  const entries = Object.entries(costByCurrency ?? {});
  if (entries.length === 0) {
    if (knownCostSpans !== undefined && knownCostSpans === 0) {
      return 'Unknown (not reported)';
    }
    return 'Unknown';
  }
  return entries.map(([cur, amt]) => formatCurrencyAmount(amt, cur)).join(' + ');
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

export function formatPercent(ratio: number | null | undefined): string {
  if (ratio === null || ratio === undefined || Number.isNaN(ratio)) return '0.0%';
  return `${(ratio * 100).toFixed(1)}%`;
}
