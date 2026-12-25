'use strict';

/**
 * 唯一暴露给 renderer 的桌面桥。
 * 页面不能 require/fs/spawn；只拿到：
 *  - rpc：JSON-RPC 2.0 转发到 Python 后端；
 *  - windowCmd：无边框窗口控制；
 *  - info：是否为桌面壳/版本；
 *  - onMaximizeChange：监听 main 的 maximize/unmaximize 事件。
 */
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('kagentDesktop', {
  rpc: (payload) => ipcRenderer.invoke('kagent:rpc', payload),
  windowCmd: (cmd) => ipcRenderer.invoke('kagent:window', cmd),
  info: () => ipcRenderer.invoke('kagent:info'),
  onMaximizeChange: (callback) => {
    const listener = (_event, value) => callback(Boolean(value));
    ipcRenderer.on('window:maximized', listener);
    return () => ipcRenderer.removeListener('window:maximized', listener);
  },
});
