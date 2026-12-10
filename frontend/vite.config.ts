import { defineConfig } from 'vite';

const port = Number(process.env.ARCHITECT_UI_PORT ?? 5173);
const proxy = Object.fromEntries(['/api', '/graphql'].map((prefix) => [
  prefix,
  { target: process.env.ARCHITECT_API_PROXY ?? 'http://127.0.0.1:8000' },
]));

export default defineConfig({
  server: {
    port, strictPort: true, proxy,
  },
  preview: { host: '127.0.0.1', port, strictPort: true, proxy },
});
