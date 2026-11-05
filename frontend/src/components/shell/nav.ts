import {
  CircleQuestionMark,
  FileStack,
  FolderOpen,
  ListTodo,
  Repeat2,
  Settings2,
} from 'lucide-react'

export type NavKey = 'split' | 'convert' | 'tasks' | 'results' | 'settings' | 'help'

export interface NavItem {
  key: NavKey
  label: string
  hint: string
  icon: typeof FileStack
}

export const NAV_ITEMS: NavItem[] = [
  { key: 'split', label: '分件', hint: '分件合并（档案）', icon: FileStack },
  { key: 'convert', label: '转换', hint: '通用格式互转', icon: Repeat2 },
  { key: 'tasks', label: '任务', hint: '队列与历史', icon: ListTodo },
  { key: 'results', label: '结果', hint: '输出文件与预览', icon: FolderOpen },
  { key: 'settings', label: '设置', hint: '输出与默认参数', icon: Settings2 },
  { key: 'help', label: '帮助', hint: '使用说明', icon: CircleQuestionMark },
]
