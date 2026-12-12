'use client';

import React, { useState } from 'react';
import { AlertCircle, Check, Copy, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import type { Environment, TraceProvenance, TraceStatus } from '@/lib/types';

export function LoadingPanel({ rows = 4 }: { rows?: number }) {
  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <Skeleton className="h-5 w-48" />
        {Array.from({ length: rows }).map((_, i) => (
          <Skeleton key={i} className="h-8 w-full" />
        ))}
      </CardContent>
    </Card>
  );
}

export function EmptyStatePanel({
  title,
  description,
  action,
  icon,
}: {
  title: string;
  description: string;
  action?: React.ReactNode;
  icon?: React.ReactNode;
}) {
  return (
    <Card>
      <CardContent className="flex flex-col items-center justify-center py-12 text-center">
        {icon ? <div className="mb-3 text-muted-foreground">{icon}</div> : null}
        <h3 className="text-sm font-semibold">{title}</h3>
        <p className="mt-1 max-w-md text-xs text-muted-foreground">{description}</p>
        {action ? <div className="mt-4">{action}</div> : null}
      </CardContent>
    </Card>
  );
}

export function ErrorStatePanel({
  title = 'Unable to load data',
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <Card className="border-destructive/30">
      <CardContent className="flex flex-col items-start justify-between gap-3 p-4 sm:flex-row sm:items-center">
        <div className="flex items-start gap-2.5">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
          <div>
            <p className="text-sm font-medium text-destructive">{title}</p>
            <p className="text-xs text-muted-foreground">{message}</p>
          </div>
        </div>
        {onRetry ? (
          <Button variant="outline" size="sm" onClick={onRetry}>
            <RefreshCw className="h-3.5 w-3.5" />
            Retry
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}

export function CopyButton({
  value,
  label = 'Copy',
  ariaLabel,
}: {
  value: string;
  label?: string;
  ariaLabel?: string;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Fallback for restricted clipboard environments
      const textarea = document.createElement('textarea');
      textarea.value = value;
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand('copy');
      document.body.removeChild(textarea);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    }
  };

  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      onClick={handleCopy}
      aria-label={ariaLabel ?? label}
    >
      {copied ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
      {copied ? 'Copied' : label}
    </Button>
  );
}

export function TraceStatusBadge({ status }: { status: TraceStatus }) {
  switch (status) {
    case 'ended':
      return <Badge variant="success">Completed</Badge>;
    case 'error':
      return <Badge variant="destructive">Error</Badge>;
    case 'started':
      return <Badge variant="warning">In Progress</Badge>;
    default:
      return <Badge variant="secondary">Created</Badge>;
  }
}

export function EnvironmentBadge({ environment }: { environment: Environment }) {
  switch (environment) {
    case 'production':
      return <Badge variant="destructive">production</Badge>;
    case 'staging':
      return <Badge variant="warning">staging</Badge>;
    default:
      return <Badge variant="secondary">development</Badge>;
  }
}

const PROVENANCE_LABELS: Record<TraceProvenance, string> = {
  live_provider: 'Live Provider',
  deterministic_fixture: 'Deterministic Fixture',
  failure_demo: 'Failure Demo',
  user_submitted: 'User Submitted',
};

export function ProvenanceBadge({
  provenance,
}: {
  provenance?: TraceProvenance | string | null;
}) {
  if (!provenance) return null;
  const label =
    PROVENANCE_LABELS[provenance as TraceProvenance] ?? provenance.replaceAll('_', ' ');
  const variant =
    provenance === 'live_provider'
      ? 'success'
      : provenance === 'failure_demo'
        ? 'destructive'
        : provenance === 'deterministic_fixture'
          ? 'secondary'
          : 'outline';
  return (
    <Badge variant={variant} data-testid={`provenance-badge-${provenance}`}>
      {label}
    </Badge>
  );
}
