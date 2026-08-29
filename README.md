# 📊 持仓管家 - 跨平台股票持仓管理工具

基于 **Electron + Python + SQLite** 的桌面应用，支持 Mac / Windows 双系统，替代你 Windows 上的 VBA 宏 Excel 表格。

## ✨ 核心功能

- **多账户管理**：支持多个券商账户分开管理，统一汇总
- **实时行情刷新**：一键批量更新所有持仓股票最新价格（新浪财经数据源）
- **自动盈亏计算**：实时计算市值、盈亏金额、收益率
- **资产总览**：总资产、总成本、总盈亏、收益率一目了然
- **本地数据存储**：SQLite 本地数据库，数据不上传，隐私安全
- **跨平台通用**：一套代码，Mac / Windows 都能用

## 🚀 快速启动

### Mac 系统
```bash
# 进入项目目录，双击或终端执行
./start-mac.sh
```

### Windows 系统
```
双击 start-win.bat
```

### 环境要求
- **必需**：Python 3.7+（Mac 自带，Windows 需自行安装）
- **可选**：Node.js 16+（用于 Electron 桌面端，不装也能用浏览器模式）

## 📖 使用说明

### 第一步：添加账户
1. 点击左侧「账户列表」旁边的 **+** 号
2. 输入账户名称（如：华泰证券、东方财富）
3. 保存即可

### 第二步：添加持仓
1. 点击右上角 **+ 添加持仓**
2. 选择所属账户、输入股票代码、持仓数量、成本价
3. 股票代码输入后会自动填充股票名称（可手动修改）
4. 保存后即可在列表中看到

### 第三步：刷新行情
点击顶部 **🔄 刷新行情** 按钮，自动批量更新所有持仓的最新价格，并重新计算盈亏。

> 💡 提示：非交易时间刷新可能获取到的是收盘价，属于正常情况

## 🏗️ 项目结构

```
stock-portfolio-app/
├── backend/                 # Python 后端
│   ├── app.py              # Flask API 服务主入口
│   ├── database.py         # SQLite 数据库操作
│   ├── crawler.py          # 股票行情爬虫
│   └── requirements.txt    # Python 依赖
├── frontend/                # Electron 前端
│   ├── main.js             # Electron 主进程
│   ├── preload.js          # 预加载脚本
│   ├── index.html          # 主页面
│   ├── style.css           # 样式
│   ├── renderer.js         # 前端交互逻辑
│   └── package.json        # Node 依赖
├── start-mac.sh            # Mac 一键启动脚本
├── start-win.bat           # Windows 一键启动脚本
└── README.md               # 说明文档
```

## 🔧 技术说明

### 后端
- **Flask**：轻量 Web 框架，提供 REST API
- **SQLite**：本地文件数据库，无需安装，数据存 `backend/portfolio.db`
- **新浪财经接口**：免费公开行情接口，无需注册 API Key

### 前端
- **Electron**：打包成桌面应用，跨平台兼容
- **原生 HTML/CSS/JS**：无框架依赖，轻量快速

## 📦 打包成独立应用（可选）

### Mac 打包
```bash
cd frontend
npm run build-mac
```

### Windows 打包
```bash
cd frontend
npm run build-win
```

打包后生成可直接运行的应用程序，无需依赖 Python/Node 环境（需额外配置 Python 打包，推荐 PyInstaller）。

## 🔄 数据迁移

### 从旧 Excel 导入
可以写一个简单 Python 脚本读取你的 Excel 持仓表，批量调用 `/api/holdings` 接口导入。如需帮助可自行扩展 `backend/` 下的导入脚本。

### 多设备同步
数据库文件就是 `backend/portfolio.db`，可以通过云盘（iCloud / OneDrive / 百度云）同步该文件实现多设备数据互通。

## ⚠️ 注意事项

1. **行情延迟**：免费公开接口有 1-3 秒延迟，不适合做高频交易，仅适合资产查看
2. **交易时间**：非交易时间获取的是最新收盘价
3. **数据备份**：建议定期备份 `portfolio.db` 文件
4. **网络要求**：刷新行情需要联网，本地查看无需网络

## 🚧 可扩展功能（后续可加）

- [ ] 资产历史曲线图
- [ ] 每日收益记录
- [ ] 持仓分类（行业/板块）
- [ ] 分红记录管理
- [ ] 导入 Excel 持仓
- [ ] 港股/美股支持
- [ ] 手机端查看（Flutter）

