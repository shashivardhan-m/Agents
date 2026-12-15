'use client';

import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BellRing, Check, Play, Plus, Trash2 } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { EmptyStatePanel, ErrorStatePanel, LoadingPanel } from '@/components/common/state-panels';
import { ApiError } from '@/lib/api-client';
import { formatTimestamp } from '@/lib/format';
import { acknowledgeIncident, createAlertRule, deleteAlertRule, evaluateAlerts, listAlertIncidents, listAlertRules, resolveIncident } from '@/lib/phase2-api';
import type { AlertEvaluateResponse } from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

const METRICS = [
  'eval_pass_rate',
  'eval_mean_score',
  'grounding_rate',
  'guardrail_block_rate',
  'guardrail_decisions',
  'trace_error_rate',
  'failed_eval_runs',
] as const;

function severityVariant(sev: string) {
  if (sev === 'critical' || sev === 'high') return 'destructive' as const;
  if (sev === 'medium') return 'warning' as const;
  return 'secondary' as const;
}

export function AlertsView() {
  const queryClient = useQueryClient();
  const { activeProject, organizations, projects, canWrite, orgsLoading, projectsLoading } = useWorkspace();
  const projectId = activeProject?.id ?? '';

  const [name, setName] = useState('');
  const [metric, setMetric] = useState<string>('eval_pass_rate');
  const [op, setOp] = useState('lt');
  const [threshold, setThreshold] = useState('0.8');
  const [windowMinutes, setWindowMinutes] = useState('60');
  const [cooldownMinutes, setCooldownMinutes] = useState('60');
  const [severity, setSeverity] = useState('high');
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [lastEval, setLastEval] = useState<AlertEvaluateResponse | null>(null);

  const rulesQuery = useQuery({ queryKey: ['alert-rules', projectId], enabled: Boolean(projectId), queryFn: () => listAlertRules(projectId) });
  const incidentsQuery = useQuery({ queryKey: ['alert-incidents', projectId], enabled: Boolean(projectId), queryFn: () => listAlertIncidents(projectId) });

  if (orgsLoading || projectsLoading) return <LoadingPanel rows={4} />;
  if (organizations.length === 0 || projects.length === 0 || !activeProject) {
    return <EmptyStatePanel icon={<BellRing className="h-8 w-8" />} title="No active project" description="Select or create a project to configure quality alerts." />;
  }

  const rules = rulesQuery.data ?? [];
  const incidents = incidentsQuery.data ?? [];

  const invalidate = async () => {
    await queryClient.invalidateQueries({ queryKey: ['alert-rules', projectId] });
    await queryClient.invalidateQueries({ queryKey: ['alert-incidents', projectId] });
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault(); setError(null); setNotice(null);
    const thresholdValue = Number(threshold);
    const windowValue = Number(windowMinutes);
    const cooldownValue = Number(cooldownMinutes);
    if (Number.isNaN(thresholdValue) || Number.isNaN(windowValue) || Number.isNaN(cooldownValue)) { setError('Threshold, window, and cooldown must be numbers'); return; }
    try {
      const rule = await createAlertRule(projectId, { name: name.trim(), metric, operator: op, threshold: thresholdValue, window_minutes: windowValue, cooldown_minutes: cooldownValue, severity });
      setName('');
      setNotice(`Alert “${rule.name}” created: ${rule.metric} ${rule.operator} ${rule.threshold}.`);
      await invalidate();
    } catch (err) { setError(err instanceof ApiError ? err.message : 'Failed to create alert rule'); }
  };

  const handleEvaluate = async () => {
    setError(null); setNotice(null);
    try {
      const res = await evaluateAlerts(projectId);
      setLastEval(res);
      setNotice(`Evaluated ${res.checked.length} rules; fired ${res.fired_count} incident(s).`);
      await invalidate();
    } catch (err) { setError(err instanceof ApiError ? err.message : 'Alert evaluation failed'); }
  };

  const handleDelete = async (ruleId: string) => {
    setError(null);
    try { await deleteAlertRule(projectId, ruleId); await invalidate(); }
    catch (err) { setError(err instanceof ApiError ? err.message : 'Failed to delete alert rule'); }
  };

  const handleAck = async (incidentId: string) => {
    setError(null);
    try { await acknowledgeIncident(projectId, incidentId); await invalidate(); }
    catch (err) { setError(err instanceof ApiError ? err.message : 'Failed to acknowledge incident'); }
  };

  const handleResolve = async (incidentId: string) => {
    setError(null);
    try { await resolveIncident(projectId, incidentId); await invalidate(); }
    catch (err) { setError(err instanceof ApiError ? err.message : 'Failed to resolve incident'); }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Alerts</h1>
        <p className="text-sm text-muted-foreground">Threshold alerts over evaluation pass rate, grounding, guardrail blocks and trace errors. Rules also evaluate automatically via the worker beat schedule (every 5 minutes) with per-rule cooldowns.</p>
      </div>
      {error ? <p className="text-xs text-destructive">{error}</p> : null}
      {notice ? <p className="text-xs text-emerald-600 dark:text-emerald-400">{notice}</p> : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle className="text-sm">Create alert rule</CardTitle></CardHeader>
          <CardContent>
            <form onSubmit={handleCreate} className="space-y-3">
              <div><Label htmlFor="al-name">Name</Label><Input id="al-name" required value={name} onChange={(e) => setName(e.target.value)} placeholder="eval-quality-drop" /></div>
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <Label htmlFor="al-metric">Metric</Label>
                  <select id="al-metric" className="mt-1 h-9 w-full rounded-md border bg-background px-2 text-sm" value={metric} onChange={(e) => setMetric(e.target.value)}>
                    {METRICS.map((m) => <option key={m} value={m}>{m}</option>)}
                  </select>
                </div>
                <div>
                  <Label htmlFor="al-op">Operator</Label>
                  <select id="al-op" className="mt-1 h-9 w-full rounded-md border bg-background px-2 text-sm" value={op} onChange={(e) => setOp(e.target.value)}>
                    <option value="lt">lt (&lt;)</option><option value="lte">lte (≤)</option><option value="gt">gt (&gt;)</option><option value="gte">gte (≥)</option><option value="eq">eq (=)</option><option value="ne">ne (≠)</option>
                  </select>
                </div>
                <div><Label htmlFor="al-threshold">Threshold</Label><Input id="al-threshold" required value={threshold} onChange={(e) => setThreshold(e.target.value)} placeholder="0.8" /></div>
              </div>
              <div className="grid grid-cols-3 gap-2">
                <div><Label htmlFor="al-window">Window (minutes)</Label><Input id="al-window" value={windowMinutes} onChange={(e) => setWindowMinutes(e.target.value)} /></div>
                <div><Label htmlFor="al-cooldown">Cooldown (min)</Label><Input id="al-cooldown" value={cooldownMinutes} onChange={(e) => setCooldownMinutes(e.target.value)} /></div>
                <div>
                  <Label htmlFor="al-severity">Severity</Label>
                  <select id="al-severity" className="mt-1 h-9 w-full rounded-md border bg-background px-2 text-sm" value={severity} onChange={(e) => setSeverity(e.target.value)}>
                    <option value="low">low</option><option value="medium">medium</option><option value="high">high</option><option value="critical">critical</option>
                  </select>
                </div>
              </div>
              <Button type="submit" size="sm" disabled={!canWrite}><Plus className="mr-1 h-3.5 w-3.5" /> Create rule</Button>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle className="text-sm">Evaluate now</CardTitle><CardDescription>Checks every enabled rule against current metrics and fires incidents for breaches (deduped by open incident + cooldown).</CardDescription></CardHeader>
          <CardContent className="space-y-3">
            <Button type="button" size="sm" onClick={handleEvaluate} disabled={!canWrite}><Play className="mr-1 h-3.5 w-3.5" /> Evaluate alerts</Button>
            {lastEval ? (
              <div className="space-y-1.5 text-xs">
                {lastEval.checked.map((c) => (
                  <div key={c.rule_id} className="flex items-center justify-between rounded-md border px-3 py-2">
                    <span>{c.name}: {c.metric} {c.operator} {c.threshold} = {c.value ?? 'no data'}</span>
                    <span className="flex gap-1.5">
                      <Badge variant={c.breached ? 'destructive' : 'success'}>{c.breached ? 'breached' : 'ok'}</Badge>
                      {c.fired ? <Badge variant="warning">fired</Badge> : null}
                    </span>
                  </div>
                ))}
                {lastEval.checked.length === 0 ? <p className="text-muted-foreground">No enabled rules to check.</p> : null}
              </div>
            ) : <p className="text-xs text-muted-foreground">No evaluation yet this session. The background beat evaluates every 5 minutes.</p>}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader><CardTitle className="text-sm">Rules &amp; incidents</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          {rulesQuery.isLoading ? <LoadingPanel rows={3} /> : null}
          {rulesQuery.isError ? <ErrorStatePanel message={(rulesQuery.error as Error).message} /> : null}
          {!rulesQuery.isLoading && rules.length === 0 ? <EmptyStatePanel title="No alert rules yet" description="Create a rule such as eval_pass_rate < 0.8 over 60 minutes." /> : null}
          <div className="space-y-1.5">
            {rules.map((rule) => (
              <div key={rule.id} className="flex items-center justify-between rounded-md border px-3 py-2 text-xs">
                <span><span className="font-medium">{rule.name}</span> <span className="text-muted-foreground">{rule.metric} {rule.operator} {rule.threshold} · window {rule.window_minutes}m · cooldown {rule.cooldown_minutes}m</span></span>
                <span className="flex items-center gap-1.5">
                  <Badge variant={severityVariant(rule.severity)}>{rule.severity}</Badge>
                  <Badge variant={rule.enabled ? 'success' : 'secondary'}>{rule.enabled ? 'enabled' : 'disabled'}</Badge>
                  {canWrite ? <Button type="button" size="sm" variant="ghost" onClick={() => handleDelete(rule.id)} aria-label={`Delete ${rule.name}`}><Trash2 className="h-3.5 w-3.5" /></Button> : null}
                </span>
              </div>
            ))}
          </div>
          <div className="space-y-1.5">
            <p className="text-xs font-semibold">Incidents &amp; delivery history</p>
            {incidentsQuery.isLoading ? <LoadingPanel rows={2} /> : incidents.length === 0 ? <p className="text-xs text-muted-foreground">No incidents fired yet.</p> : null}
            {incidents.map((inc) => (
              <div key={inc.id} className="space-y-1 rounded-md border px-3 py-2 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>
                    <Badge variant={severityVariant(inc.severity)}>{inc.severity}</Badge>{' '}
                    {String((inc.payload as Record<string, unknown> | null)?.metric ?? 'metric')} = {inc.metric_value ?? '—'} (threshold {inc.threshold ?? '—'}) · {formatTimestamp(inc.fired_at)}
                  </span>
                  <span className="flex items-center gap-1.5">
                    {typeof (inc.payload as Record<string, unknown> | null)?.notification_status === 'string' ? (
                      <Badge variant="outline">
                        delivery: {String((inc.payload as Record<string, unknown>).notification_status)}
                      </Badge>
                    ) : null}
                    <Badge variant={inc.status === 'resolved' ? 'success' : inc.status === 'acknowledged' ? 'warning' : 'destructive'}>
                      {inc.status}
                    </Badge>
                    {canWrite && inc.status === 'firing' ? (
                      <Button type="button" size="sm" variant="outline" onClick={() => handleAck(inc.id)}>
                        <Check className="mr-1 h-3.5 w-3.5" /> Acknowledge
                      </Button>
                    ) : null}
                    {canWrite && inc.status !== 'resolved' ? (
                      <Button type="button" size="sm" variant="outline" onClick={() => handleResolve(inc.id)}>Resolve</Button>
                    ) : null}
                  </span>
                </div>
                {typeof (inc.payload as Record<string, unknown> | null)?.notification_error === 'string' ? (
                  <p className="text-[11px] text-destructive">
                    Delivery error: {String((inc.payload as Record<string, unknown>).notification_error)}
                  </p>
                ) : null}
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
