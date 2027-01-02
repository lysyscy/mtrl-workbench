import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const base = process.env.MTRL_FRONTEND_BASE || '/preview/';
if (!['/app/', '/preview/'].includes(base)) throw new Error('Unsupported frontend base');
const apiOrigin = process.env.MTRL_API_ORIGIN || 'http://127.0.0.1:8037';

export default defineConfig({
  plugins: [react()],
  base,
  resolve: { tsconfigPaths: true },
  server: {
    proxy: {
      '/api': apiOrigin,
      '/static': apiOrigin,
      '/login': apiOrigin,
      '/m15': apiOrigin,
      '/visual-version': apiOrigin,
    },
  },
  build: { manifest: true },
});
