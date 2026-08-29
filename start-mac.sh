#!/bin/bash
# Mac 启动脚本

cd "$(dirname "$0")"

echo "======================================"
echo "  持仓管家 - 启动中..."
echo "======================================"

# 检查 Python3
if ! command -v python3 &> /dev/null; then
    echo "❌ 未检测到 python3，请先安装 Python 3"
    exit 1
fi

# 安装 Python 依赖（首次运行）
if [ ! -d "backend/__pycache__" ]; then
    echo "📦 首次运行，正在安装 Python 依赖..."
    pip3 install -r backend/requirements.txt
fi

# 检查 Node.js
if ! command -v npm &> /dev/null; then
    echo ""
    echo "⚠️  未检测到 npm，将使用浏览器模式运行"
    echo "   如需完整桌面应用，请安装 Node.js 后执行 npm install"
    echo ""
    echo "正在启动后端服务..."
    python3 backend/app.py &
    sleep 2
    echo "后端已启动，请在浏览器打开: http://127.0.0.1:5800"
    echo "（直接打开 frontend/index.html 也可使用）"
    wait
    exit 0
fi

# 安装前端依赖（首次运行）
if [ ! -d "frontend/node_modules" ]; then
    echo "📦 正在安装 Electron 依赖..."
    cd frontend && npm install && cd ..
fi

echo "🚀 启动应用..."
cd frontend && npm start
