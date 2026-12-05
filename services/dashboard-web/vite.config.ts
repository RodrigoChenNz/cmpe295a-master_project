import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    // 0.0.0.0 so the container's port mapping reaches it.
    host: true,
    port: 5173,
    strictPort: true,
    // Inside Docker on Windows and macOS the bind mount delivers no file
    // events, so the dev server would keep serving the old code until a
    // restart. The compose file sets VITE_POLL=1; polling is not needed on a
    // host checkout.
    watch: process.env.VITE_POLL === '1' ? { usePolling: true, interval: 1000 } : undefined,
  },
  build: { outDir: 'dist', sourcemap: true },
});
