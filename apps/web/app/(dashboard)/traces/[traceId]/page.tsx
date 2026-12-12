import { TraceWaterfallView } from '@/components/traces/trace-waterfall-view';

export default async function TraceDetailPage({
  params,
}: {
  params: Promise<{ traceId: string }>;
}) {
  const { traceId } = await params;
  return <TraceWaterfallView traceId={decodeURIComponent(traceId)} />;
}
