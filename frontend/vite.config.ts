import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { loadEnv, type Plugin } from 'vite';
import { defineConfig } from 'vitest/config';

/**
 * Stamps a content-derived cache version and exact precache allowlist into `dist/sw.js` at build
 * time so every deployment bumps SW caches automatically with zero extra PWA runtime dependencies.
 */
function krikbuzzSwStampPlugin(): Plugin {
  return {
    name: 'krikbuzz-sw-stamp',
    apply: 'build',
    closeBundle() {
      const distDir = path.resolve(fileURLToPath(new URL('./dist', import.meta.url)));
      const swPath = path.join(distDir, 'sw.js');
      if (!fs.existsSync(swPath)) return;

      const precache: string[] = [
        '/',
        '/index.html',
        '/manifest.webmanifest',
        '/icon.svg',
        '/icons/icon-192.png',
        '/icons/icon-512.png',
        '/icons/maskable-192.png',
        '/icons/maskable-512.png',
      ];
      const assetsDir = path.join(distDir, 'assets');
      if (fs.existsSync(assetsDir)) {
        for (const name of fs.readdirSync(assetsDir).sort()) {
          // Precache core JS, CSS, and primary latin fonts; avoid bloating install with vietnamese subsets.
          if (
            name.endsWith('.js') ||
            name.endsWith('.css') ||
            (name.endsWith('.woff2') && !name.includes('vietnamese'))
          ) {
            precache.push(`/assets/${name}`);
          }
        }
      }

      const hash = crypto
        .createHash('sha256')
        .update(precache.join('\n'))
        .digest('hex')
        .slice(0, 12);
      const raw = fs.readFileSync(swPath, 'utf8');
      const stamped = raw
        .replaceAll('__KRIKBUZZ_CACHE_VERSION__', hash)
        .replaceAll('__KRIKBUZZ_PRECACHE_URLS__', JSON.stringify(precache));
      if (stamped.includes('__KRIKBUZZ_')) {
        throw new Error('Service worker template placeholders were not fully replaced.');
      }
      fs.writeFileSync(swPath, stamped, 'utf8');
    },
  };
}

export default defineConfig(({ mode }) => {
  // VITE_* values may come from the repository-level .env or from the container environment.
  const env = { ...loadEnv(mode, '..', 'VITE_'), ...process.env };
  const backend = env.VITE_DEV_PROXY_TARGET ?? 'http://localhost:8000';

  return {
    plugins: [react(), tailwindcss(), krikbuzzSwStampPlugin()],
    resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
    build: {
      rolldownOptions: {
        output: {
          codeSplitting: {
            groups: [
              {
                name: 'vendor-react',
                test: /node_modules[\\/](react|react-dom|react-router|@tanstack[\\/]react-query)[\\/]/,
                priority: 20,
              },
            ],
          },
        },
      },
    },
    server: {
      host: true,
      port: 5173,
      strictPort: true,
      // Same-origin in development: the browser only ever talks to the Vite server.
      proxy: {
        '/api': { target: backend, changeOrigin: true },
        '/ws': { target: backend, ws: true, changeOrigin: true },
      },
      // Bind mounts on Windows do not deliver file events reliably, so Docker enables polling.
      watch: env.VITE_USE_POLLING === 'true' ? { usePolling: true, interval: 300 } : undefined,
    },
    test: {
      environment: 'jsdom',
      setupFiles: ['./src/test/setup.ts'],
      restoreMocks: true,
    },
  };
});
