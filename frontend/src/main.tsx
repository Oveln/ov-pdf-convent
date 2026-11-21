import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'

/** Dynamic desktop ports have separate web storage origins; hydrate before React mounts. */
function hydrateDesktopPreferences() {
  const bridge = window.ovDesktop
  if (!bridge?.loadPreferences) return
  let saved
  try { saved = bridge.loadPreferences() }
  catch (error) { return '桌面设置无法读取，本次使用默认设置。' + String(error) }
  const originalSet = Storage.prototype.setItem
  const originalRemove = Storage.prototype.removeItem
  const originalClear = Storage.prototype.clear
  for (const [key, value] of Object.entries(saved.local)) originalSet.call(localStorage, key, value)
  const snapshot = (storage: Storage) => {
    const values: Record<string, string> = {}
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i)
      if (key?.startsWith('ov.')) values[key] = storage.getItem(key) ?? ''
    }
    return values
  }
  // Task/upload mirrors belong to one backend process. Persist only local preferences.
  const persist = () => bridge.savePreferences({ local: snapshot(localStorage), session: {} })
  Storage.prototype.setItem = function (key: string, value: string) {
    originalSet.call(this, key, value)
    if (this === localStorage && key.startsWith('ov.')) persist()
  }
  Storage.prototype.removeItem = function (key: string) {
    originalRemove.call(this, key)
    if (this === localStorage && key.startsWith('ov.')) persist()
  }
  Storage.prototype.clear = function () { originalClear.call(this); if (this === localStorage) persist() }
  return saved.warning
}

async function bootstrap() {
  const warning = hydrateDesktopPreferences()
  if (warning) {
    const notice = document.createElement('div')
    notice.setAttribute('role', 'alert')
    notice.textContent = warning
    notice.style.cssText = 'position:fixed;z-index:9999;top:12px;right:12px;max-width:min(560px,calc(100vw - 24px));padding:10px 36px 10px 16px;background:#fff4d6;color:#593c00;font-size:13px;border:1px solid #d6bd78;border-radius:4px'
    const dismiss = document.createElement('button')
    dismiss.type = 'button'
    dismiss.setAttribute('aria-label', '关闭设置恢复提示')
    dismiss.textContent = '×'
    dismiss.style.cssText = 'position:absolute;right:10px;top:8px;font-size:18px'
    dismiss.onclick = () => notice.remove()
    notice.append(dismiss)
    document.body.append(notice)
  }
  // Settings applies its theme at module load, so import the app after hydration.
  const { default: App } = await import('./App.tsx')
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
}
void bootstrap().catch((error: unknown) => {
  document.getElementById('root')!.textContent = '工作台启动失败，请检查数据目录权限后重启。' + String(error)
})
