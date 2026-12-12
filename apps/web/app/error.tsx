'use client';

import { Button } from '@/components/ui/button';

export default function GlobalError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center p-6 text-center">
      <h2 className="text-lg font-semibold">Something went wrong</h2>
      <p className="mt-1 max-w-md text-xs text-muted-foreground">
        An unexpected interface error occurred. Retry the request or reload the workspace.
      </p>
      <Button type="button" size="sm" className="mt-4" onClick={reset}>
        Try again
      </Button>
    </div>
  );
}
