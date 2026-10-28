const { app, BrowserWindow, ipcMain, Notification } = require('electron');
const path = require('path');
const { spawn } = require('child_process');

let mainWindow;
let pythonProcess;

// 启动 Python 后端服务
function startPythonBackend() {
  const pythonScript = path.join(__dirname, '..', 'backend', 'app.py');
  
  // 尝试用 python3 启动，Mac 默认有
  const pythonCmd = process.platform === 'win32' ? 'python' : 'python3';
  
  pythonProcess = spawn(pythonCmd, [pythonScript], {
    stdio: 'pipe',
    detached: false
  });

  pythonProcess.stdout.on('data', (data) => {
    console.log('[Python]', data.toString());
  });

  pythonProcess.stderr.on('data', (data) => {
    console.error('[Python Error]', data.toString());
  });

  pythonProcess.on('close', (code) => {
    console.log(`Python 后端退出，代码: ${code}`);
  });

  console.log('Python 后端已启动，端口 5800');
}

// 标的跟踪 P0 预警的系统通知（设计方案 4.2：P0 走应用内横幅 + 系统通知）
// 通知由渲染进程触发，主进程只负责弹窗与"点击回到对应标的"的回传。
ipcMain.handle('notify', (event, payload) => {
  try {
    const p = payload || {};
    if (!Notification.isSupported()) return { ok: false, reason: 'unsupported' };
    const n = new Notification({
      title: String(p.title || '持仓管家'),
      body: String(p.body || ''),
      silent: !!p.silent
    });
    n.on('click', () => {
      if (!mainWindow) return;
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
      if (p.code) mainWindow.webContents.send('notify-click', { code: p.code });
    });
    n.show();
    return { ok: true };
  } catch (e) {
    console.error('[notify]', e.message);
    return { ok: false, reason: e.message };
  }
});

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1200,
    height: 800,
    minWidth: 900,
    minHeight: 600,
    title: '持仓管家 - 多账户股票资产管理',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      nodeIntegration: false,
      contextIsolation: true
    }
  });

  mainWindow.loadFile('index.html');
  
  // 开发时打开调试工具
  // mainWindow.webContents.openDevTools();
}

app.whenReady().then(() => {
  // 先启动 Python 后端
  startPythonBackend();
  // 等后端启动一下再打开窗口
  setTimeout(createWindow, 1500);

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  // 关闭时杀掉 Python 进程
  if (pythonProcess) {
    pythonProcess.kill();
  }
  if (process.platform !== 'darwin') app.quit();
});

app.on('before-quit', () => {
  if (pythonProcess) {
    pythonProcess.kill();
  }
});
