import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useState } from 'react';
import { createBrowserRouter } from 'react-router';
import { RouterProvider } from 'react-router/dom';
import { ErrorBoundary } from './ErrorBoundary';
import { appRoutes } from './routes';

export function App() {
  // Created once per mounted app so tests and hot reloads never share cache or history.
  const [queryClient] = useState(() => new QueryClient());
  const [router] = useState(() => createBrowserRouter(appRoutes));

  return (
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </ErrorBoundary>
  );
}
