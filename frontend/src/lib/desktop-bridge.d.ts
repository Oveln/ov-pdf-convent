export interface ElectronDesktopInfo {
  mode: 'electron'
  version: string
  platform: string
  packaged: boolean
  dataDir: string
  logDir: string
  mainLogDir: string
}
export interface DesktopPreferences {
  warning?: string
  local: Record<string, string>
  session: Record<string, string>
}
export interface ElectronDesktopBridge {
  pickFolder(initial?: string): Promise<string>
  pickFile(types?: string[]): Promise<string>
  getInfo(): Promise<ElectronDesktopInfo>
  loadPreferences(): DesktopPreferences
  savePreferences(value: DesktopPreferences): boolean
}
declare global {
  interface Window {
    ovDesktop?: ElectronDesktopBridge
  }
}
