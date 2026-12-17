import { defineConfig } from 'vite';

export default defineConfig({
  base: './',
  server: { port: 5176 },
  build: { target: 'es2022' },
});
