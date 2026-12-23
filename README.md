# Whimbox 奇想盒完整安装与更新助手

集**全机自动检测、从零完整安装、前后端与依赖一键更新、公开路线增量同步、事务回滚**于一体的独立工具（**原生图形界面 GUI + 命令行 CLI 双模合一**）。

**单个独立 Windows x64 EXE 开箱即用：电脑上无需预先安装 Python，甚至无需预先安装奇想盒！**

## 快速上手（推荐：单文件独立 EXE）

前往 [Releases](https://github.com/tesly03/whimbox-updater/releases) 直接下载最新的 **`whimbox-updater-vX.Y.Z.exe`**，放到任意位置（桌面、下载目录或任意文件夹均可），直接**双击运行**即可打开图形界面：

1. **自动检测**：启动后自动从当前目录、历史记录、Windows 注册表及 `C:`–`Z:` 常见路径查找本机是否已安装奇想盒，并分别检测 **Electron 前端**、**内置 Python 环境**、**Python 后端与依赖**、**路线脚本** 四项状态。
2. **未安装？从零一键装好**：如果本机尚未安装奇想盒，直接选择英文安装路径（默认 `C:\Program Files\whimbox_app`，也可点击“浏览选择…”改为 `D:\Games\whimbox_app` 等纯英文目录），点击 **「一键完整安装奇想盒」**，程序会自动完成：
   - 下载并校验官方 **Electron 前端安装包 (`whimbox_app-setup.exe`)** 并静默安装；
   - 自动解压前端内置 **`Python312.zip`** 初始化 `python-embedded` 运行环境（若未勾选前端，则自动下载官方嵌入式 Python 3.12.8 校验 SHA256 并引导 `pip`）；
   - 通过国内高速 PyPI 镜像自动安装 **奇想盒后端 (`whimbox`) 及全部第三方运行依赖**，并执行完整性与入口自检；
   - 自动拉取并部署 **`WhimboxScripts` 公开路线脚本**，装完即可直接点击界面上的 **「启动奇想盒」** 开玩！
3. **已安装？一键满血全更新**：默认同时勾选前端、内置 Python + 后端与依赖、公开路线脚本；哪一项有新版或缺失就自动更新/补齐哪一项，不再需要手动去 GitHub 扒安装包。
4. **可视化路线订阅与定时更新**：点击路线卡片上的 **「管理订阅…」** 可直接搜索勾选感兴趣的路线；点击 **「每日自动更新…」** 可直接注册或移除 Windows 每日定时更新计划任务。

## 便携包与批处理入口（可选）

如果习惯使用 `.bat` 批处理或脚本自动化，也可下载 `whimbox-updater-vX.Y.Z-windows-x64.zip`（源码用户可下载 `source.zip`）：

| 入口 | 作用 |
| --- | --- |
| 直接双击 `whimbox-updater.exe` | 打开原生图形界面（GUI），可视化检测、完整安装、更新、管理订阅与回滚 |
| `update_now.bat` / `update_all.bat` | 命令行模式：自动检测并一键完整安装/更新前端、内置 Python、后端及路线 |
| `update_backend_only.bat` | 命令行模式：仅安装/更新内置 Python、后端与路线（跳过前端） |
| `update_frontend.bat` | 命令行模式：仅使用官方 NSIS 安装器静默安装/更新 Electron 前端 |
| `check_only.bat` | 仅检查本地与远端前后端版本及更新说明，不修改本地文件 |
| `rollback.bat` | 从最近一次完整备份恢复后端版本 |
| `subscriptions.bat` | 普通权限记事本编辑订阅清单，保存关闭后同步路线 |
| `install_task.bat` | 注册每日 09:00 自动更新计划任务（支持 `-Time`、`-AppDir`、`-StopRunning`、`-NoFrontend`、`-BackgroundS4U`） |

## 核心可靠性与安全设计

- **全机智能定位**：按“运行目录向上查找 → `%LOCALAPPDATA%\WhimboxUpdater\settings.json` 历史路径 → Windows 注册表（64/32 位 `Uninstall` 与 `com.nikkigallery.whimbox_app`）→ 全盘常见目录扫描 → 默认路径”自动定位，无需强制将更新器塞进安装目录。
- **智能进程守卫**：修改前后端前自动检测目标目录下的 `whimbox_app.exe` 与内置 `python.exe`。若前端正在运行，GUI 会弹窗询问是否自动关闭后继续（CLI 可传 `--stop-running`）；若前端已退出仅残留后台 `python.exe` 孤儿进程，默认自动安全清理。
- **免限流可信校验链、网络代理与并发分段加速**：优先直连 GitHub REST API（支持 `ETag` 304 缓存与可选 `GITHUB_TOKEN`）；触发 403 限流时自动切换至零配额的 `releases.atom` + `expanded_assets` 与 Git Smart-HTTP `info/refs`；直连受阻时自动回退至多代理通道并跨独立运营方交叉比对 SHA256 摘要。文件传输与版本信任解耦，内置 **下载通道（智能选择 / 官方直连 / 公共加速源 / 自定义加速源，支持前缀与 `{url}` / `{url_encoded}` / `{host}` / `{path}` 模板）** × **网络代理（跟随系统代理 / 手动 HTTP·HTTPS·SOCKS5 / 不使用代理直连网卡）** 双层网络配置，系统代理模式下国内公共镜像自动直连避免 429 绕路；支持 1 字节 `GET Range` 连通探测、大文件 **1 / 2 / 4 / 8 段并发 Range 下载**、慢速通道自动切源续传与全文件 SHA256 校验后原子落盘。
- **自动补齐依赖 + 事务回滚**：全新安装或新版后端新增/升级 `Requires-Dist` 依赖时，自动启用国内 PyPI 镜像（中科大/清华/腾讯/阿里云）同步依赖；常规小版本无新增依赖时默认走离线极速 `--no-deps` 安装（几秒完成），并在安装前自动创建带 SHA256 快照的事务备份，健康检查未通过时自动回滚至更新前版本。
- **增量路线同步**：无新提交且本地文件齐全时零下载秒过；少量文件名订阅直接按需单文件拉取；同时兼容仓库文件名与奇想盒界面显示名称（`info.name`），保护本地自定义与修改过的路线文件。

> **路径提示**：奇想盒官方 Electron/NSIS 前端安装器要求安装目录为**纯英文路径**（不含中文字符，例如 `C:\Program Files\whimbox_app` 或 `D:\Games\whimbox_app`）。更新器在下载前会自动校验并给出明确提示。

## 命令行参数与环境变量

同一个 `whimbox-updater.exe`（或 `python whimbox_updater.py`）同时支持 GUI 与完整 CLI 参数：

```powershell
.\whimbox-updater.exe                           # 默认打开图形界面 (GUI)
.\whimbox-updater.exe --cli                     # 命令行一键完整安装或更新（前端 + Python + 后端 + 路线）
.\whimbox-updater.exe --cli --no-frontend       # 仅安装/更新后端与路线，跳过前端
.\whimbox-updater.exe --cli --no-backend --no-scripts --install-frontend  # 仅安装/更新前端
.\whimbox-updater.exe --scripts-only            # 仅增量同步公开路线脚本
.\whimbox-updater.exe --check                   # 仅检查本地与远端最新版本
.\whimbox-updater.exe --check-self              # 检查更新器自身是否有新版本
.\whimbox-updater.exe --list-scripts            # 列出全部远端公开路线及显示名
.\whimbox-updater.exe --rollback                # 回滚至最近一次完整后端备份
.\whimbox-updater.exe --stop-running            # 自动关闭正在运行的奇想盒后执行更新
.\whimbox-updater.exe --force                   # 强制重装当前版本后端并重拉路线
.\whimbox-updater.exe --no-sync-deps            # 严格离线安装 wheel，禁止联网补齐新依赖
.\whimbox-updater.exe --watch "家园日常,祈愿树林 星荧草"
.\whimbox-updater.exe --watch ""                # 清空订阅限制，恢复全量同步
.\whimbox-updater.exe --direct                  # 仅直连 GitHub，不使用任何第三方通道
.\whimbox-updater.exe --source-mode auto --concurrency 4  # 指定通道模式 (auto/direct/public/custom) 与并发段数 (auto/1/2/4/8)
.\whimbox-updater.exe --net-proxy system        # 跟随系统代理（默认，国内公共镜像自动直连）
.\whimbox-updater.exe --net-proxy 127.0.0.1:10809  # 手动指定 HTTP/HTTPS 或 socks5://127.0.0.1:10808 代理
.\whimbox-updater.exe --net-proxy none          # 不使用代理，全部直连本机网卡
.\whimbox-updater.exe --proxy "https://your-mirror.example/"
.\whimbox-updater.exe --source-mode custom --custom-endpoint "https://cf.example.com/proxy?url={url}" --cli
.\whimbox-updater.exe --source-mode custom --custom-type edgeone_v7 --custom-endpoint "https://gh.example.com" --cli
.\whimbox-updater.exe --test-channels           # 1 字节 Range 探测当前可用通道与延迟
.\whimbox-updater.exe --verify-download         # 下载固定公开样本至临时目录并校验 SHA256（不改动安装目录）
.\whimbox-updater.exe --app-dir "D:\Games\whimbox_app" --data-dir "D:\UpdaterData" --cli
.\whimbox-updater.exe --print-app-dir           # 输出自动识别到的奇想盒目录
.\whimbox-updater.exe --print-data-dir          # 输出当前数据与备份目录
.\whimbox-updater.exe --version
.\whimbox-updater.exe --help
```

可选环境变量：
- `GITHUB_TOKEN` / `GH_TOKEN`：仅用于直连 `api.github.com` 提升限额，绝不发送给网页端或第三方代理。
- `WHIMBOX_PROXIES`：逗号分隔的自定义 HTTPS 代理前缀列表，或设为 `direct` 表示仅直连。
- `WHIMBOX_SOURCE_MODE`：下载通道模式（`auto` / `direct` / `public` / `custom`）。
- `WHIMBOX_CONCURRENCY`：大文件并发分段数（`auto` / `1` / `2` / `4` / `8`）。
- `WHIMBOX_NET_PROXY`：网络代理配置（`system` / `none` / `127.0.0.1:10809` / `socks5://127.0.0.1:10808`）。
- `WHIMBOX_V7_ENDPOINT` / `WHIMBOX_V7_KEY`：可选自建 EdgeOne V7 自定义 HTTPS 域名与密钥（GUI 环境下推荐直接保存到 Windows 凭据管理器，绝不写入配置文件或日志；普通用户无需配置）。

## 配置、日志与备份目录

数据默认存放在当前用户可写目录下，按奇想盒目标安装路径隔离：

```text
%LOCALAPPDATA%\WhimboxUpdater\
  settings.json                # 记住最近使用的奇想盒安装目录
  <安装路径标识>\
    watchlist.json             # 路线订阅配置（[] 表示全量同步）
    state.json                 # 最近一次检查/安装/回滚状态记录
    scripts_state.json         # 路线仓库 commit 增量同步状态
    releases_cache.json        # Release 列表与 ETag 缓存
    downloads\                 # 安装包缓存与断点续传临时文件
    logs\                      # 按日期归档的详细运行日志（保留 14 天）
    backups\                   # 后端版本备份（保留 3 份）与路线备份（保留 10 份）
```

## GitHub 云端构建与校验

每次推送到 `main` 或发起 PR 会运行 Ubuntu + Windows 双平台 `CI` 回归测试；推送 `vX.Y.Z` 标签后，[Windows x64 release 工作流](https://github.com/tesly03/whimbox-updater/actions) 会自动运行全套单测、使用固定版本 PyInstaller 构建内置 GUI + CLI 的独立单文件 EXE、执行 CLI 与 `--smoke-test-gui` 图形界面冒烟测试、生成 `SHA256SUMS.txt` 与 GitHub 构建溯源证明（`actions/attest-build-provenance`）。

校验下载文件：

```powershell
Get-FileHash .\whimbox-updater-v2.1.0.exe -Algorithm SHA256
```

## 项目说明与许可

本工具通过公开的 `nikkigallery/Whimbox` Releases 与 `nikkigallery/WhimboxScripts` 仓库自动化完成奇想盒部署与更新，不包含或二次打包奇想盒本体文件，也不访问任何付费私有接口。本项目与奇想盒官方无关联，奇想盒商标及相关资源归原作者所有。

[MIT License](LICENSE)
