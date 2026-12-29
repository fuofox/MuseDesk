# macOS 开发版

此分支在上游 Windows 版本基础上开发。Windows 仍使用 `app_main.py`；macOS 使用 `app_macos.py`。原生账号容器使用 macOS 14 起提供的公开 WebKit 数据仓库与代理 API。

## 安装与运行

Apple Silicon 开发包为 `release/MuseDesk-macOS-arm64.dmg`，可将 MuseDesk 拖入 Applications。此开发包使用 ad-hoc 本地签名，尚未经过 Developer ID 签名和 Apple 公证。不要关闭系统安全检查；本机开发时也可从源码启动。

源码环境需要 Python 3.12、Node.js 22 和 pnpm：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend build
.venv/bin/python app_macos.py
```

默认启用原生内嵌 WebKit 账号页。Chrome / Edge 仅用于外部浏览器模式，需另外安装。

可选参数：

- `--data-dir /绝对路径/测试工作区`：使用独立工作区。
- `--external-only`：仅使用外部浏览器；也可作为 WebKit 登录不兼容时的回退。
- `--debug`：开启工作台调试器。不要在带真实凭据的工作区中调试。
- `--smoke-test`：使用一次性空白工作区检查界面和数据桥接后退出，不访问真实账号或钥匙串。

## 已实现

- Cocoa / WKWebView 工作台，复用 React 界面与 Python 业务层。
- 每账号独立且持久的 WKWebsiteDataStore，切换账号不共享 Cookie、缓存和本地存储；账号页不注入 Python 桥接。
- 每账号独立代理配置，使用已有 HTTP / SOCKS5 中继或 Mihomo。WebKit 明确禁止代理故障后回退直连。
- 无代理账号也使用专用本地直连中继，避免系统 HTTP 代理与出口核对使用不同线路。
- 返回工作台、前进后退、刷新、账号切换、外部浏览器回退、文件上传与下载对话框。
- 复用额度 DOM 探针和原有额度服务，支持手动检测、自动调度及取消；已有草稿、当前活动账号或登录弹窗不会被后台检测打扰。
- Skill 填入草稿、对话书签、文件复制、原生明暗主题、工作台锁定、⌘K / ⌘1–9 / ⌘反引号快捷键。
- 独立 Chrome / Edge 配置模式、浏览器路径检测、Finder 打开与定位、最小化到 Dock、工作区单实例锁。
- 删除账号时移除对应 WebKit 数据仓库；重置环境将旧仓库标识随存档保留，恢复环境可恢复对应本机登录状态。
- 工作区复制为 WebKit 生成新标识，副本需要重新登录，避免原工作区与副本共享登录仓库。
- 原生 `.app`、ZIP、DMG、SHA-256 校验文件构建，以及 Apple Silicon / Intel CI 构建任务。

## 数据与安全存储

默认工作区：`~/Library/Application Support/MuseDesk`。

代理凭据与配置备份使用 cryptography AES-GCM，密钥保存在原生 macOS Keychain，没有明文降级。首次使用可能触发系统钥匙串授权。Windows DPAPI 格式保持不变，不能在 macOS 直接解密；Windows 数据迁移工具尚未提供。

WebKit 的实际浏览器数据由系统按应用身份管理。工作区保存仓库标识，并在正常关闭时为持久 Cookie 写入钥匙串密钥加密的检查点，用于解决快速退出时 Cookie 尚未落盘的问题；会话 Cookie 不跨重启恢复。复制工作区会清除副本中的 Cookie 检查点并生成新标识，因此副本需要重新登录。配置备份不含 WebKit Cookie；在其他设备或其他应用身份下需要重新登录。源码 Python 与打包应用的系统身份可能不同，开发环境中的登录不保证可直接带入安装包。

macOS 配置备份同样依赖原用户钥匙串，不是跨设备备份。

## 验证与边界

已在 Apple Silicon Mac 上验证原生窗口与实际打包应用的启动；本地 WebKit 测试覆盖 Cookie / 本地存储隔离、重开及跨应用进程持久化、无原生桥接、指定代理路由、工作台锁定、额度适配和测试仓库清理。

仍需真实 Muse 账号验收网页登录、第三方 OAuth、额度页面 DOM 兼容性以及真实代理供应商。自动额度功能已接线，测试使用本地页面与模拟额度返回，不能替代真实账号验证。实际钥匙串授权也尚未进行人工验收。

当前未实现截图填入、独立窗口排列与自动更新，这些入口在 macOS 界面中关闭。WebKit 自行管理内存，不套用 Windows WebView2 的休眠策略。外部浏览器与内嵌 WebKit 的登录互相独立。

默认路由为 VPN / TUN 时，内置 Mihomo 出站绑定暂不启用，避免未经验证的回环；可使用手动代理。Apple Developer ID 签名、公证与正式发布尚未完成。Intel 构建由 CI 验证，不能替代 Intel 实机交互验收。

## 本地检查

```sh
.venv/bin/python -m unittest discover -s tests -p test_macos.py -v
.venv/bin/python -m unittest discover -s tests -p test_services.py -v
.venv/bin/python -m unittest discover -s tests -p test_runtime_sync.py -v
.venv/bin/python -m unittest discover -s tests -p test_consistency.py -v
pnpm --dir frontend test
pnpm --dir frontend build
.venv/bin/python app_macos.py --smoke-test
.venv/bin/python scripts/smoke_macos_webkit.py
.venv/bin/python scripts/smoke_macos_persistence.py
```

WebKit 验证脚本仅使用一次性账号、本地 HTTP 页面和拒绝请求的本地 CONNECT 代理，并在退出前删除测试数据仓库。不会登录真实网站或改写系统代理。

完整上游测试包含 Windows WMI、Win32 和 WebView2 专用断言，继续在 Windows CI 中执行。

## 构建

```sh
.venv/bin/python -m pip install 'pyinstaller>=6.20,<7'
.venv/bin/python scripts/build_macos.py --dmg
# 验证实际打包应用，不访问真实账号或钥匙串
./dist/MuseDesk.app/Contents/MacOS/MuseDesk --smoke-test
```

只构建当前机器架构。`--identity 'Developer ID Application: …'` 可指定已有签名身份；脚本不读取或上传 Apple 凭据，也不自动提交公证。CI 使用独立 Apple Silicon / Intel 运行器生成各自架构的开发包。

## 公开 API 参考

- [WebKit WKWebsiteDataStore 头文件](https://github.com/WebKit/WebKit/blob/main/Source/WebKit/UIProcess/API/Cocoa/WKWebsiteDataStore.h)
- [Apple Network HTTP CONNECT proxy](https://developer.apple.com/documentation/network/nw_proxy_config_create_http_connect(_:_:))
- [GitHub 托管运行器架构](https://docs.github.com/en/actions/how-tos/write-workflows/choose-where-workflows-run/choose-the-runner-for-a-job)
