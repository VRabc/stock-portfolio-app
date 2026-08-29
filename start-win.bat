@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ======================================
echo   持仓管家 - 启动中...
echo ======================================

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo ❌ 未检测到 python，请先安装 Python 3
    pause
    exit /b 1
)

if not exist "backend\__pycache__" (
    echo 📦 首次运行，正在安装 Python 依赖...
    pip install -r backend\requirements.txt
)

where npm >nul 2>nul
if %errorlevel% neq 0 (
    echo.
    echo ⚠️  未检测到 npm，将使用浏览器模式运行
    echo    如需完整桌面应用，请安装 Node.js
    echo.
    echo 正在启动后端服务...
    start python backend\app.py
    timeout /t 2 /nobreak >nul
    echo 后端已启动，请在浏览器打开: http://127.0.0.1:5800
    pause
    exit /b 0
)

if not exist "frontend\node_modules" (
    echo 📦 正在安装 Electron 依赖...
    cd frontend && npm install && cd ..
)

echo 🚀 启动应用...
cd frontend && npm start
