import path from 'node:path'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  // 兼容离线老机器的浏览器：CSS 降级（oklch→rgb、展开 @layer）、JS 语法下探
  build: {
    target: ['chrome90', 'edge90', 'firefox90', 'safari14'],
  },
  css: {
    transformer: 'lightningcss',
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/ws': { target: 'ws://127.0.0.1:8000', ws: true },
    },
  },
})
