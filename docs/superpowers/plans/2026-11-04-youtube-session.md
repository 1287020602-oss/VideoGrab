# YouTube 专用登录窗口 Implementation Plan

> 已终止专用调试窗口方案。2026-11-04 用户反馈 Google 拒绝登录，并明确要求先给测试包自行试用。下方是原试验计划，不再执行。

## 调整后的最小交付

- [x] 撤回调试登录 helper、入口和专属测试，不发布被证实无法登录的功能。
- [x] Firefox 来源回归测试先红后绿；复用普通浏览器与现有 yt-dlp，不增加依赖。
- [x] 保留 Edge / Chrome、公开模式禁用登录状态，以及原有字号与中英文设置。
- [x] 重新构建 2.3.3 beta.1；中英文最大字号、手机服务、公开模式及打包客户端 smoke test 均通过，仅称测试包，不称已恢复下载。
- [ ] 提交本次源码并生成安装包、便携包、源码依赖包及校验文件。
- [ ] 验证 GitHub 授权后上传；预发布，不覆盖旧稳定版。授权不可用则提供本地包并明确说明未上传。

---

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement inline with RED/GREEN tests. User requested direct, efficient repair and approved the dedicated-window design in chat.

**Goal:** 在不关闭现有 Edge 的情况下为 VideoGrab 提供可由用户正常登录的 YouTube 专用会话。
**Architecture:** 独立 Edge profile + loopback CDP；只把 YouTube 域 cookies 放入本地 yt-dlp cookiejar。桌面复用现有浏览器页面和解析/下载入口。
**Tech Stack:** Python 3.12、CustomTkinter、websockets、yt-dlp、系统 Edge。
**Spec:** ../specs/2026-11-04-youtube-session-design.md

## Global Constraints

- 不关闭现有浏览器，不读取默认 profile，不降低浏览器安全保护。
- 只在显式选择专用会话且 URL 为 youtube.com / youtu.be 的 HTTPS 页面时读取凭据；公开网页不可读取。
- 凭据不写入 cookie 文件，不进入日志、Git 或发布附件。
- 真实登录和验证码交由用户；成功声明需真实视频验证。

## Review Focus

profile 文件过期、端口被占用时不接错服务；恶意/远程 CDP 地址被拒；非 YouTube 域不能拿到 cookie；未登录/窗口已关时不能假装可用；网络读取不能卡住 Tk 主线程。

### Task 1: 会话 helper 与调用边界

**Files:** 新建 outputs/VideoGrab/youtube_session.py、work/test_youtube_session.py；修改 app.py、.gitignore。
**Interfaces:** open_session(profile: Path) -> None；attach_session(cookiejar, profile: Path, url: str) -> int；SessionUnavailable。_base_options 只接受已知旧浏览器，不把专用模式作为 cookiesfrombrowser。

- [ ] 添加 unittest：域名后缀欺骗/HTTP/凭据 URL 被拒；非 YouTube URL 不访问 profile；cookie 域过滤；profile 不可用失败；loopback websocket 与 profile browser path 精确匹配。
- [ ] 运行原测试与新测试，先观察新 helper 缺失导致测试失败。
- [ ] 最小实现 helper，使用原生 Edge 独立 profile 与内存 cookiejar，网络调用仅在工作线程。
- [ ] 接入浏览器页、显式会话选择、解析和下载两个调用点；保持公开模式不使用此 helper。
- [ ] 运行新/旧完整测试，预期全部通过；检查 profile 启动参数包含独立目录和 127.0.0.1，不包含关闭现有进程或禁用保护参数。

### Task 2: 构建与用户验收

**Files:** app.py、mobile/server.py、work/VideoGrab.iss、work/version_info.txt、work/build_release.ps1、README、CHANGELOG。

- [ ] 提高版本为 2.3.3，打包前运行完整测试，生成客户端。
- [ ] 启动可操作的本地修复版，检查最大字号与中英文入口；不覆盖正在使用的旧版。
- [ ] 由用户打开专用窗口亲自登录；登录后使用原链接验证解析与下载，不把仅离线通过说成恢复。
- [ ] 真实验证后做分支审查、提交并按既有授权上传公开仓库和产品包；登录受阻则保留修复分支、说明未完成，不发布“已修好”。
