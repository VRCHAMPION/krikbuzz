import { Outlet } from 'react-router';

export function AppShell() {
  return (
    <>
      <a href="#main" className="skip-link">
        Skip to main content
      </a>
      <main id="main" tabIndex={-1}>
        <Outlet />
      </main>
    </>
  );
}
