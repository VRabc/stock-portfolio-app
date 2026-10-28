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

# 安装 Python 依赖
# 判据用「依赖能否导入」，而不是 backend/__pycache__：
# __pycache__ 是构建产物（已被 .gitignore 忽略），任何一次缓存清理都会让它消失，
# 从而被误判成"首次运行"、反复触发 pip3 install（新版 macOS 还会直接报错）。
if ! python3 -c "import flask, flask_cors, requests" >/dev/null 2>&1; then
    echo "📦 缺少 Python 依赖，正在安装..."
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
