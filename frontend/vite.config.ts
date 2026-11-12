import path from 'node:path'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      // Node 20.11+ / 22 原生 ESM：__dirname 在 ESM 作用域不存在；
      // 用 import.meta.dirname 兼容 `vite build --configLoader native`（受限环境绕过 exec 探测）
      '@': path.resolve(import.meta.dirname, './src'),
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
