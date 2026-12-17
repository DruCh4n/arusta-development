import { defineConfig } from 'vite';

// Served from https://druch4n.github.io/arusta-development/app/ — relative base keeps assets working there.
export default defineConfig({
  base: './',
  build: { chunkSizeWarningLimit: 1200 },
});
