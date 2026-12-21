import { Component, type ErrorInfo, type ReactNode } from 'react';

export function ErrorFallback() {
  return (
    <div role="alert" className="mx-auto max-w-xl px-4 py-10">
      <h1 className="text-2xl font-bold">Something went wrong</h1>
      <p className="mt-2 text-muted">
        The page hit an unexpected error. Reloading usually fixes it.
      </p>
      <button
        type="button"
        onClick={() => window.location.reload()}
        className="mt-4 min-h-11 rounded-md bg-accent px-4 font-semibold text-[#1a1200]"
      >
        Reload page
      </button>
    </div>
  );
}

interface Props {
  children: ReactNode;
}

/** Last-resort boundary: keeps a rendering error from leaving a blank screen. */
export class ErrorBoundary extends Component<Props, { failed: boolean }> {
  override state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  override componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('Unhandled UI error', error, info.componentStack);
  }

  override render() {
    return this.state.failed ? <ErrorFallback /> : this.props.children;
  }
}
