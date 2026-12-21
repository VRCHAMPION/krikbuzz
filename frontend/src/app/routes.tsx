import { Link, type RouteObject } from 'react-router';
import { StatusPage } from '@/features/status/StatusPage';
import { AppShell } from './AppShell';
import { ErrorFallback } from './ErrorBoundary';

function NotFound() {
  return (
    <section className="mx-auto max-w-xl px-4 py-10">
      <h1 className="text-2xl font-bold">Page not found</h1>
      <Link to="/" className="mt-4 inline-block text-accent underline">
        Back to the start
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
      { index: true, element: <StatusPage /> },
      { path: '*', element: <NotFound /> },
    ],
  },
];
