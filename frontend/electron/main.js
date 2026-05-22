/**
 * Electron main process.
 *
 * Responsibilities:
 *  1. Find a free TCP port for the Python backend.
 *  2. Spawn the FastAPI/uvicorn process in the backend/ directory.
 *  3. Wait until /api/health returns 200.
 *  4. Open the BrowserWindow pointing at Vite dev server (dev) or dist/ (prod).
 *  5. Kill the Python process on quit.
 */

const { app, BrowserWindow, ipcMain, dialog } = require('electron')
const path = require('path')
const net  = require('net')
const http = require('http')
const fs   = require('fs')
const { spawn } = require('child_process')

const IS_DEV = process.env.VITE_DEV === '1' || !app.isPackaged

let mainWindow = null
let pythonProc = null

// ── Port finder ──────────────────────────────────────────────────────────────
function findFreePort () {
  return new Promise((resolve, reject) => {
    const srv = net.createServer()
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address()
      srv.close(() => resolve(port))
    })
    srv.on('error', reject)
  })
}

// ── Backend health poll ───────────────────────────────────────────────────────
function waitForBackend (port, retries = 40, delay = 500) {
  return new Promise((resolve, reject) => {
    let attempts = 0
    const check = () => {
      attempts++
      const req = http.get(`http://127.0.0.1:${port}/api/health`, (res) => {
        if (res.statusCode === 200) {
          resolve()
        } else if (attempts < retries) {
          setTimeout(check, delay)
        } else {
          reject(new Error(`Backend health check failed after ${retries} attempts`))
        }
      })
      req.on('error', () => {
        if (attempts < retries) setTimeout(check, delay)
        else reject(new Error('Backend never became ready'))
      })
      req.end()
    }
    check()
  })
}

// ── Spawn Python backend ──────────────────────────────────────────────────────
function startPython (port) {
  const backendDir = IS_DEV
    ? path.join(__dirname, '..', '..', 'backend')
    : path.join(process.resourcesPath, 'backend')

  console.log(`[electron] Starting Python backend on port ${port} in ${backendDir}`)

  // Prefer the qlgui conda env Python; fall back to system python
  const CONDA_PYTHON = 'C:\\Users\\Ram\\.conda\\envs\\qlgui\\python.exe'
  const pythonExe = require('fs').existsSync(CONDA_PYTHON) ? CONDA_PYTHON : 'python'

  const py = spawn(
    pythonExe,
    ['-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', String(port)],
    {
      cwd: backendDir,
      env: { ...process.env, PYTHONUNBUFFERED: '1', BACKEND_PORT: String(port) },
    }
  )

  py.stdout.on('data', d => console.log('[python]', d.toString().trim()))
  py.stderr.on('data', d => console.error('[python]', d.toString().trim()))
  py.on('exit', code => console.log(`[python] exited with code ${code}`))

  return py
}

// ── Create browser window ─────────────────────────────────────────────────────
function createWindow (backendPort) {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 800,
    minWidth: 900,
    minHeight: 600,
    title: 'QuantLib GUI',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      additionalArguments: [`--backend-port=${backendPort}`],
    },
  })

  if (IS_DEV) {
    mainWindow.loadURL('http://localhost:5173')
    mainWindow.webContents.openDevTools()
  } else {
    mainWindow.loadFile(path.join(__dirname, '..', 'dist', 'index.html'))
  }

  mainWindow.on('closed', () => { mainWindow = null })
}

// ── TIPS confirm save / load (IPC) ───────────────────────────────────────────

ipcMain.handle('tips:save-confirm', async (_event, jsonString) => {
  const { filePath, canceled } = await dialog.showSaveDialog(mainWindow, {
    title: 'Save TIPS Confirm',
    defaultPath: `tips-confirm-${new Date().toISOString().slice(0, 10)}.json`,
    filters: [{ name: 'TIPS Confirm', extensions: ['json'] }],
  })
  if (canceled || !filePath) return { ok: false }
  fs.writeFileSync(filePath, jsonString, 'utf8')
  return { ok: true, filePath }
})

ipcMain.handle('tips:load-confirm', async () => {
  const { filePaths, canceled } = await dialog.showOpenDialog(mainWindow, {
    title: 'Load TIPS Confirm',
    filters: [{ name: 'TIPS Confirm', extensions: ['json'] }],
    properties: ['openFile'],
  })
  if (canceled || filePaths.length === 0) return { ok: false }
  try {
    const content = fs.readFileSync(filePaths[0], 'utf8')
    return { ok: true, data: JSON.parse(content) }
  } catch (err) {
    return { ok: false, error: err.message }
  }
})

// ── App lifecycle ─────────────────────────────────────────────────────────────
app.whenReady().then(async () => {
  try {
    const port = await findFreePort()
    pythonProc = startPython(port)

    console.log('[electron] Waiting for backend...')
    await waitForBackend(port)
    console.log(`[electron] Backend ready on port ${port}`)

    createWindow(port)
  } catch (err) {
    console.error('[electron] Startup failed:', err)
    app.quit()
  }
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})

app.on('will-quit', () => {
  if (pythonProc) {
    pythonProc.kill()
    pythonProc = null
  }
})

app.on('activate', async () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    // Should not normally happen — backend is already running
    if (mainWindow === null) createWindow(parseInt(process.env.BACKEND_PORT || '8765'))
  }
})
