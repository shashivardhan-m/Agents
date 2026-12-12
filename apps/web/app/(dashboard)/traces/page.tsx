import { Suspense } from 'react';
import { TraceExplorerView } from '@/components/traces/trace-explorer-view';
import { LoadingPanel } from '@/components/common/state-panels';

export default function TracesPage() {
  return (
    <Suspense fallback={<LoadingPanel rows={6} />}>
      <TraceExplorerView />
    </Suspense>
  );
}
