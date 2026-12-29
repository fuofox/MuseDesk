# macOS 开发版

此分支在上游 Windows 版基础上开发。Windows 仍使用 `app_main.py`；macOS 使用 `app_macos.py`。

## 运行

需要 macOS、Python 3.12、Node.js 22、pnpm，以及 Chrome 或 Edge。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend build
.venv/bin/python app_macos.py
```

可使用 `--data-dir /绝对路径/测试工作区` 指定独立工作区，`--debug` 开启 WebKit 调试器。不要将真实凭据用于调试。

## 首个里程碑

- Cocoa / WKWebView 工作台，复用 React 界面与 Python 业务层。
- 每账号独立 Chrome / Edge 用户目录；点击打开账号时调用原有出口核对流程。
- 原生浏览器路径检测、Finder 打开与定位、工作区单实例锁。
- 默认数据目录：`~/Library/Application Support/MuseDesk`。
- 代理凭据和备份使用 cryptography AES-GCM；密钥保存到原生 macOS Keychain。没有明文降级。首次使用可能触发系统钥匙串授权。
- 手动代理中继和 Mihomo 启动完成平台适配，真实线路需单独验证。
- macOS CI 覆盖平台适配、服务和增量同步；Windows CI 保留。
- 已在 Apple Silicon Mac 完成 Cocoa 窗口、工作台渲染、快照桥接及临时账号创建的启动验证。

## 当前边界

- 内嵌账号窗口尚未实现，主打开操作暂时使用外部浏览器。
- 自动额度巡检、窗口排列、截图填入和自动更新尚未实现；界面会标注开发版，相关请求明确返回暂不支持。
- Skill 管理、复制和文件导出可复用；自动填入外部浏览器尚未实现。
- macOS 外部浏览器激活可能触发辅助功能授权；可手动从 Dock 切换。关闭账号使用 SIGTERM 请求该账号专用浏览器进程退出，应先保存草稿。
- Windows DPAPI 加密数据不能在 macOS 解密；尚未提供跨平台迁移工具。macOS 备份也依赖本机用户钥匙串，不是跨设备备份。
- VPN/TUN 默认路由下不启动内置 Mihomo，避免未经验证的出站回环；手动代理仍可使用。
- 尚未产出签名、公证的 `.app` / DMG；尚未做真实 Muse 登录、代理供应商与 Intel Mac 验收。

## 下一阶段

1. 真机验证登录、两账号隔离、代理出口与浏览器退出恢复。
2. 选择 macOS 内嵌会话方案，验证持久隔离和每账号代理。
3. 接入额度 DOM 探针，补齐原生快捷键、菜单和窗口行为。
4. 提供 Apple Silicon / Intel 构建、签名、公证及发布流程。

## 本地检查

```sh
.venv/bin/python -m unittest discover -s tests -p test_macos.py -v
.venv/bin/python -m unittest discover -s tests -p test_services.py -v
.venv/bin/python -m unittest discover -s tests -p test_runtime_sync.py -v
pnpm --dir frontend test
pnpm --dir frontend build
# 打开并自动关闭临时 Cocoa 窗口，验证 WebKit 渲染与桥接；不使用真实账号或钥匙串
.venv/bin/python scripts/smoke_macos.py
```

完整上游测试包含 Windows WMI、Win32 和 WebView2 专用断言，应继续在 Windows CI 中执行。
