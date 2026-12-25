import { Link, type RouteObject } from 'react-router';
import { MatchCentre } from '@/features/predictions/MatchCentre';
import { StatusPage } from '@/features/status/StatusPage';
import { AppShell } from './AppShell';
import { ErrorFallback } from './ErrorBoundary';

function NotFound() {
  return (
    <section className="mx-auto max-w-xl px-4 py-12">
      <h1 className="text-2xl font-bold text-ink">Page not found</h1>
      <p className="mt-2 text-sm text-ink-2">The page you requested does not exist.</p>
      <Link
        to="/"
        className="mt-4 inline-flex min-h-10 items-center rounded-lg bg-accent px-4 text-sm font-bold text-accent-ink"
      >
        Back to live match
      </Link>
    </section>
  );
}

export const appRoutes: RouteObject[] = [
  {
    path: '/',
    element: <AppShell />,
    errorElement: <ErrorFallback />,
    children: [
      { index: true, element: <MatchCentre matchId="demo" /> },
      { path: 'status', element: <StatusPage /> },
      { path: '*', element: <NotFound /> },
    ],
  },
];
