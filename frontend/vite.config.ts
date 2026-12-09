import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const proxy = { '/api': env.MARKINIT_API_TARGET || 'http://127.0.0.1:8000' }
  return { plugins: [react()], server: { proxy }, preview: { proxy } }
})
