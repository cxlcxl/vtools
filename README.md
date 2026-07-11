# VideoDL 本地下载应用

VideoDL 把原来的 `videodl -i URL` 命令封装成一个本地应用。复制视频链接到输入框并点击“开始下载”后，任务会在后台异步执行；你可以关闭或刷新页面，稍后再回来下载文件，或者直接在访达中定位文件。

应用只监听本机 `127.0.0.1`，不会对局域网或公网开放。

## 主要功能

- 单条或批量提交视频链接，每次最多 20 条。
- 默认同时执行两个后台下载，其他任务自动排队。
- 展示排队、解析、下载、完成、失败和取消状态。
- 支持取消进行中的任务、重试失败或已取消的任务。
- 任务状态持久化，服务重启后会恢复未完成任务。
- 自动导入 `videodl_outputs/` 中已有的视频文件。
- 完成后可通过浏览器下载文件，或在访达中定位文件。
- 一个链接产生多个文件时，可以展开列表逐个下载。
- 文件接口只接受任务 ID，不允许通过 URL 读取任意本机路径。

## 环境要求

- macOS、Linux 或 Windows。
- Python 3.10 或更高版本，当前项目环境使用 Python 3.13。
- `videofetch` 下载某些格式时需要 `ffmpeg` 和 `ffprobe`。
- macOS 推荐使用项目自带的 `start.command` 启动。

检查必要命令：

```bash
python3 --version
ffmpeg -version
```

macOS 没有 `ffmpeg` 时，可以使用 Homebrew 安装：

```bash
brew install ffmpeg
```

## 首次安装

当前目录已经包含可用的 `.venv` 时，可以跳过本节。

在项目根目录执行：

```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
```

`requirements.txt` 固定使用 `videofetch==0.9.1`，避免上游升级后下载行为在没有验证的情况下发生变化。

## 启动服务

### 方式一：macOS 双击启动

在访达中双击根目录的 `start.command`。

启动后：

1. 会打开一个终端窗口并运行服务。
2. 默认浏览器会自动打开 `http://127.0.0.1:8765`。
3. 保持终端窗口运行，关闭该窗口会停止服务。

如果 macOS 提示文件没有执行权限，在项目根目录运行一次：

```bash
chmod +x start.command
```

如果系统阻止首次打开，可以在访达中右键 `start.command`，选择“打开”。

### 方式二：终端启动

```bash
./.venv/bin/python app.py
```

默认地址：

```text
http://127.0.0.1:8765
```

只启动服务、不自动打开浏览器：

```bash
./.venv/bin/python app.py --no-browser
```

修改端口：

```bash
./.venv/bin/python app.py --port 9000
```

调整同时下载的任务数，允许 `1` 到 `4`：

```bash
./.venv/bin/python app.py --workers 3
```

应用只允许绑定 loopback 地址。为了避免本机文件接口暴露到局域网，不能使用 `0.0.0.0`。

## 使用方法

### 添加单个下载

1. 在浏览器或短视频应用中复制视频分享链接。
2. 打开 VideoDL 页面。
3. 将链接粘贴到“视频链接”输入框。
4. 点击“开始下载”，或按 `Command + Enter`。
5. 任务会立即出现在“下载任务”列表中，页面无需等待下载完成。

分享文案中只要包含完整的 `http://` 或 `https://` 链接，页面也会自动提取链接。

### 批量添加下载

一次粘贴多条内容即可，推荐每行一条：

```text
https://example.com/video/1
https://example.com/video/2
https://example.com/video/3
```

前端会自动去掉空行、识别重复项并检查基本 URL 格式。合法链接仍会提交，无效内容会保留在输入框中供修改。每次最多提交 20 条，超过的链接也会保留在输入框中。

### 查看任务状态

- `排队中`：任务正在等待空闲 worker。
- `正在解析`：正在识别平台和真实媒体地址。
- `下载中`：正在写入临时任务目录，部分格式可能同时进行合并。
- `已完成`：文件已写入 `videodl_outputs/`，可以下载或定位。
- `下载失败`：任务行会显示具体错误，可点击“重新下载”。
- `已取消`：下载进程已经停止，可重新加入队列。

页面有活动任务时约每 2 秒刷新一次；没有活动任务时约每 12 秒刷新一次。也可以点击右侧刷新按钮立即获取最新状态。浏览器标签页进入后台后会暂停轮询。

上游 `videofetch` 暂时没有可复用的结构化 Web 进度回调，因此应用不会编造百分比、速度或剩余时间，只展示能够确认的阶段状态。

### 获取完成文件

任务完成后有两种方式：

- 点击“下载文件”：通过本地 HTTP 接口把文件下载到浏览器设置的目录。
- 点击文件夹图标：在 macOS 访达中直接选中对应文件。

页面右上角的“打开下载目录”会直接打开整个 `videodl_outputs/` 目录。

如果一个链接生成多个文件，任务行下方会出现“查看全部 N 个文件”，展开后可逐个下载。

## 停止服务

在启动服务的终端窗口按：

```text
Control + C
```

如果终端窗口已经丢失，可以查找占用默认端口的进程：

```bash
lsof -nP -iTCP:8765 -sTCP:LISTEN
```

确认是 VideoDL 的 Python 进程后再停止：

```bash
kill "$(lsof -tiTCP:8765 -sTCP:LISTEN)"
```

正常停止时，正在执行的任务会在下次启动后重新排队。下载输出不会被删除。

## 文件和数据目录

| 路径 | 内容 | 是否可删除 |
| --- | --- | --- |
| `videodl_outputs/` | 完成的视频和音频文件 | 谨慎，删除后页面会显示文件不存在 |
| `.videodl/downloads.sqlite3` | 任务、状态和文件索引 | 停止服务后可删除以重置列表 |
| `.videodl/tasks/` | 每次下载的临时目录和 worker 日志 | 停止服务后可清理 |
| `.videodl/home/` | 隔离后的下载器日志与缓存 | 停止服务后可清理 |
| `.videodl/app.lock` | 防止重复启动的单实例锁 | 不需要手动删除 |

应用启动时会扫描 `videodl_outputs/`，把尚未入库的媒体文件作为历史记录导入。因此删除 `.videodl/` 只会重置状态，下次启动仍会重新显示现有下载文件。

### 备份

需要保留视频和任务记录时，停止服务后同时备份：

```text
videodl_outputs/
.videodl/downloads.sqlite3
```

## 常见问题

### 页面显示“无法连接下载服务”

1. 检查启动终端是否仍在运行。
2. 确认浏览器地址和启动终端打印的端口一致。
3. 运行 `lsof -nP -iTCP:8765 -sTCP:LISTEN` 检查默认端口。
4. 停止旧进程后重新双击 `start.command`。

### 提示“VideoDL 已经在运行”

应用使用单实例锁，避免两个服务同时处理同一任务。直接打开 `http://127.0.0.1:8765` 使用已有服务；若服务已经异常退出，确认没有 Python 进程监听端口后再启动。

### 一直处于“正在解析”或“下载中”

单个任务最长运行 60 分钟，超时后会自动失败。部分网站需要浏览器解析、登录 Cookie、代理或较长的媒体合并时间。可以先取消任务，再检查 `.videodl/tasks/<任务ID>/attempt-<次数>/worker.log`。

### 下载失败

常见原因包括：

- 分享链接已失效或视频被删除。
- 视频需要登录、付费权限或特定地区网络。
- 平台接口发生变化，当前 `videofetch` 解析器已失效。
- 本机没有 `ffmpeg`，无法处理 HLS、分离音视频或合并任务。
- 磁盘空间不足，或项目目录没有写权限。

先确认原链接能在浏览器正常播放，再点击“重新下载”。平台兼容性由安装的 `videofetch` 版本决定。

### 页面显示“文件已不存在”

任务记录仍在数据库中，但对应文件已被移动、改名或删除。可以在 `videodl_outputs/` 中检查文件，或重新提交原链接。

### 双击 `start.command` 后窗口立即关闭

在终端中手动运行以查看具体错误：

```bash
cd /Users/silent/Documents/codes/python/videodl
./.venv/bin/python app.py
```

最常见原因是 `.venv` 不存在，先按“首次安装”创建环境。

## 测试与验证

运行完整测试：

```bash
./.venv/bin/python -m unittest discover -s tests -v
```

检查 Python 和前端 JavaScript 语法：

```bash
./.venv/bin/python -m py_compile app.py videodl_app/*.py tests/*.py
./.venv/bin/node --check static/app.js
```

测试覆盖任务持久化、历史文件导入、取消和重试竞态、并发同名文件、单实例锁、HTTP 安全边界，以及通过真实 `videofetch` worker 下载本地媒体的完整链路。

## 项目结构

```text
app.py                    应用入口
start.command             macOS 双击启动脚本
videodl_app/server.py     本地 HTTP 服务和 API
videodl_app/manager.py    异步队列、子进程、取消和超时
videodl_app/store.py      SQLite 任务与文件索引
videodl_app/worker.py     每个任务独立运行的 videofetch worker
static/                   单页前端
tests/                    自动化测试
videodl_outputs/          最终下载目录
```

## 使用边界

请只下载你有权保存的内容，并遵守视频平台条款和所在地法律。不要用本应用绕过付费、登录或数字版权保护。

上游 `videofetch` 使用 PolyForm Noncommercial 许可。个人和非商业使用前仍应阅读其完整许可；商业使用前必须单独确认授权条件。
