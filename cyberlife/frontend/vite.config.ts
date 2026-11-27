import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const proxy = { '/api': { target: 'http://127.0.0.1:8765', changeOrigin: false } }
export default defineConfig({
  plugins: [react()],
  build: { outDir: 'dist-v3-group-gateway' },
  server: { host: '127.0.0.1', port: 5173, strictPort: true, cors: false, proxy },
  preview: { host: '127.0.0.1', port: 4173, strictPort: true, cors: false, proxy }
})
