/** 全局声明：演示模式标记（App 层在无后端时设置）。 */
declare global {
  interface Window {
    __kagentDemo?: boolean
  }
}

export {}
