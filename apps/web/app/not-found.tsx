import Link from 'next/link';
import { Button } from '@/components/ui/button';

export default function NotFound() {
  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center p-6 text-center">
      <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">404</p>
      <h1 className="mt-2 text-xl font-semibold">Resource not found</h1>
      <p className="mt-1 max-w-md text-xs text-muted-foreground">
        The requested page or trace could not be found in your authorized workspace.
      </p>
      <Button asChild className="mt-4" size="sm">
        <Link href="/">Return to Overview</Link>
      </Button>
    </div>
  );
}
