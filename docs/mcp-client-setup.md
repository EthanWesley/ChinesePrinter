# 在常见 AI 工具中配置 ChinesePrinter MCP

本文档面向终端用户（重点覆盖中国区常用工具），说明如何把 `chinese-printer-mcp`
（截图 + 键鼠自动化）接入各类 AI Agent。所有工具的接入本质相同：AI 工具通过 **stdio**
启动一个 Python 进程，该进程再经 HTTP 连接设备 `:8849`。

```
AI 工具 ──stdio──▶ python -m chinese_printer_mcp.server ──HTTP :8849──▶ Luckfox 设备 ──USB HID──▶ 目标 PC
```

**目录**

- 国产 Agent：[WorkBuddy / CodeBuddy](#1-workbuddy--codebuddy)、[通义灵码](#2-通义灵码)、[Trae](#3-trae-ide)、[Cherry Studio](#4-cherry-studio)、[其他国产 IDE](#5-其他国产-ide)
- 国际工具：[Claude Desktop](#6-claude-desktop)、[Claude Code](#7-claude-code命令行)、[Cursor](#8-cursor)、[Cline](#9-cline-vs-code-扩展)、[Continue](#10-continue)、[Codex CLI](#11-openai-codex-cli)、[SDK](#12-自研-harness--open-interpreterpython-sdk)
- [通用准备](#0-通用准备所有工具都要先做)已放在最前，[故障排查](#13-通用故障排查)放在最后。

---

## 0. 通用准备（所有工具都要先做）

### 0.1 确认设备在线

在 PC 上执行（把 IP 换成你的设备地址）：

```bash
curl http://192.168.10.114:8849/health
```

应返回 `"ok":true` 且 `capture.available`、`keyboard.available`、`mouse.available` 均为 `true`。

### 0.2 安装 Python 包

要求 Python ≥ 3.10。在仓库根目录执行（国内建议用镜像源）：

```bash
pip install -e mcp-server -i https://pypi.tuna.tsinghua.edu.cn/simple
```

或装成包后单独安装依赖（与 `pyproject.toml` 一致）：

```bash
pip install "mcp>=1.2.0,<2" "httpx>=0.27" "pillow>=10.0" "pydantic>=2.6"
```

> 依赖 `mcp` 必须锁 `<2`。`mcp` 2.x 将 `FastMCP` 改名，与本服务器不兼容，**不要升级到 2.x**。

安装后验证（应打印设备健康 JSON）：

```bash
CHINESEPRINTER_HOST=192.168.10.114 python -c \
  'from chinese_printer_mcp.config import load_config; from chinese_printer_mcp.device import DeviceClient; print(DeviceClient(load_config()).health())'
```

### 0.3 找到你的 Python 绝对路径（关键）

**图形界面启动的 AI 工具往往找不到 `python` 命令**——它们不继承终端的 PATH。
因此配置中**强烈建议写 Python 的绝对路径**。

```bash
# Windows（Git Bash）
where python
# 典型：C:\Users\<你>\AppData\Local\Programs\Python\Python312\python.exe

# macOS / Linux
which python3
# 典型：/opt/homebrew/bin/python3
```

**推荐做法：建独立虚拟环境**，避免依赖污染：

```bash
# Windows
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e mcp-server -i https://pypi.tuna.tsinghua.edu.cn/simple

# macOS / Linux
python3 -m venv .venv
.venv/bin/python -m pip install -e mcp-server
```

后续配置中的 `python` 都替换为该虚拟环境里的绝对路径。

### 0.4 配置项说明

| 环境变量 | 含义 | 默认值 |
|---|---|---|
| `CHINESEPRINTER_HOST` | 设备 IP 或主机名 | `chinese-printer.local` |
| `CHINESEPRINTER_PORT` | 自动化通道端口 | `8849` |
| `CHINESEPRINTER_TYPEWRITER_PORT` | 打字机通道端口 | `8848` |
| `CHINESEPRINTER_CONFIG` | 指定其它 JSON 配置文件路径 | `~/.chinese-printer-mcp.json` |

**最小可用配置**：只需设置 `CHINESEPRINTER_HOST` 为你的设备 IP，其余用默认值。
启动时若报连接失败，优先检查这个变量。

---

## 1. WorkBuddy / CodeBuddy

> 本章依据 WorkBuddy 官方文档（连接器、MCP 管理）编写，适用于 WorkBuddy Code IDE 5.0 及以上。

WorkBuddy 把 MCP 服务器称为**自定义连接器**，配置入口有两处，写入同一个用户级文件。

### 1.1 图形界面入口（推荐）

**入口 A — 连接器管理页**：左侧边栏点击 **专家·技能·连接器** → **连接器** 页签 → 右上角
**自定义连接器**，可安装自定义 MCP 服务。

**入口 B — 输入框快捷面板**：点击输入框左下角 `+` → **MCP** → **配置 MCP**，打开用户级
`mcp.json`（不存在会自动创建）。

也可在对话面板右上角齿轮 → **聊天设置** → **MCP** 页查看连接状态与工具列表。

### 1.2 配置文件位置

| 系统 | 路径 |
|---|---|
| Windows | `%USERPROFILE%\.codebuddy\mcp.json` |
| macOS / Linux | `~/.codebuddy/mcp.json` |

配置对当前环境下的所有项目生效，不随仓库提交。

### 1.3 写入配置

在 `mcpServers` 下加入一项（Windows 路径用正斜杠 `/`）：

```json
{
  "mcpServers": {
    "chinese-printer": {
      "type": "stdio",
      "command": "C:/Users/<你>/.venv/Scripts/python.exe",
      "args": ["-m", "chinese_printer_mcp.server"],
      "env": {
        "CHINESEPRINTER_HOST": "192.168.10.114"
      }
    }
  }
}
```

字段说明（WorkBuddy/CodeBuddy MCP 配置）：

| 字段 | 必需 | 说明 |
|---|---|---|
| `type` | 否 | 推荐显式写 `stdio`（另有 `streamableHttp`、`sse`） |
| `command` | stdio 必需 | 启动命令或可执行文件路径 |
| `args` | 否 | 启动参数，建议与 `command` 分开填写 |
| `env` | 否 | 环境变量；本地进程中其值优先于继承的同名变量 |
| `cwd` | 否 | 工作目录，省略时用工作区根目录 |
| `disabled` | 否 | `true` 禁用、`false` 启用 |

> **重要**：`command` / `args` / `cwd` 支持 `${workspaceFolder}`、`${userHome}` 等变量，
> 但 **`env` 的值不会自动做变量展开**。因此 `CHINESEPRINTER_HOST` 请直接写设备 IP，
> 不要套用其他客户端的 `${...}` 占位写法。

### 1.4 生效与验证

保存后回到「我的 MCP」查看连接状态与工具数量；显示「已连接」后，
在对话中让它执行 `get_status`，返回 `ok: true` 即成功。

**状态说明**：设置页开关表示「配置是否启用」，输入框 `+` → MCP 面板的开关表示
「是否已连接」。设置页打开但未连接并不矛盾——到「我的 MCP」查看失败原因，
必要时点「重新连接」。

**FAQ**：若提示连接失败，确认启动命令能在当前运行环境的终端里直接执行，且所用 Python
已安装依赖；「已连接但 AI 找不到工具」时，检查单个工具是否被禁用、是否与预置集成同名。

---

## 2. 通义灵码

通义灵码通过图形界面配置 MCP，无独立配置文件。

1. 打开通义灵码 → 右上角头像 → **个人设置**（或首选项 → 设置）。
2. 搜索 **MCP**，进入 MCP 服务配置页。
3. 选择手动添加 / 编辑 JSON，把下面内容放入 `mcpServers`：

```json
{
  "mcpServers": {
    "chinese-printer": {
      "type": "stdio",
      "command": "C:/Users/<你>/.venv/Scripts/python.exe",
      "args": ["-m", "chinese_printer_mcp.server"],
      "env": { "CHINESEPRINTER_HOST": "192.168.10.114" }
    }
  }
}
```

4. 保存后在 MCP 列表确认服务已启用，在对话框直接描述任务即可调用。

> 通义灵码的 MCP 配置界面在不同版本间位置略有差异（欢迎语「MCP 工具」链接或个人设置入口），
> 以你当前版本界面为准；JSON 结构与其他工具通用。

---

## 3. Trae IDE

1. 打开 Trae 右侧 AI 对话面板 → 右上角 **AI 功能管理** → **MCP** → **添加 → 手动添加**。
2. 粘贴 JSON 配置并确认：

```json
{
  "mcpServers": {
    "chinese-printer": {
      "command": "C:/Users/<你>/.venv/Scripts/python.exe",
      "args": ["-m", "chinese_printer_mcp.server"],
      "env": { "CHINESEPRINTER_HOST": "192.168.10.114" }
    }
  }
}
```

配置文件位置（也可直接编辑）：

| 范围 | 路径 |
|---|---|
| 用户级 | `%APPDATA%\Trae CN\User\mcp.json`（Windows） |
| 项目级 | 项目根目录 `.trae/mcp.json` |

保存后在 MCP 列表确认连接状态。

---

## 4. Cherry Studio

国内常用桌面客户端，走 GUI 配置：

1. 打开 **设置 → MCP 服务器 → 添加服务器**。
2. 填写：
   - 名称：`chinese-printer`
   - 类型：`stdio`
   - 命令：Python 绝对路径（见 0.3）
   - 参数：`-m` `chinese_printer_mcp.server`
   - 环境变量：新增一行 `CHINESEPRINTER_HOST` = `192.168.10.114`
3. 保存后打开开关，工具列表出现 5 个工具即成功。

---

## 5. 其他国产 IDE

CodeGeeX、MarsCode、豆包代码助手等国产 AI IDE 的 MCP 配置**结构与上面完全一致**：
在设置中找到 MCP / MCP Servers，添加一项 `stdio` 服务器，填入 `command`、`args`、`env`。

核心三要素（复制到任何工具都适用）：

```json
{
  "command": "C:/Users/<你>/.venv/Scripts/python.exe",
  "args": ["-m", "chinese_printer_mcp.server"],
  "env": { "CHINESEPRINTER_HOST": "192.168.10.114" }
}
```

若某工具要求把这段包在 `mcpServers` 里，就按前面各章的格式包一层；若它提供图形化字段，
则分别填到「命令 / 参数 / 环境变量」三栏。

---

## 6. Claude Desktop

### 6.1 打开配置文件

菜单 **Claude → Settings… → Developer → Edit Config**：

| 系统 | 路径 |
|---|---|
| macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Windows | `%APPDATA%\Claude\claude_desktop_config.json` |
| Linux | `~/.config/Claude/claude_desktop_config.json` |

### 6.2 写入配置（Windows 路径用正斜杠 `/` 或双反斜杠 `\\`）

```json
{
  "mcpServers": {
    "chinese-printer": {
      "command": "C:/Users/<你>/.venv/Scripts/python.exe",
      "args": ["-m", "chinese_printer_mcp.server"],
      "env": { "CHINESEPRINTER_HOST": "192.168.10.114" }
    }
  }
}
```

### 6.3 生效与验证

**完全退出** Claude Desktop 后重新启动（不是关窗口）。输入框左下角
“Add files, connectors, and more” → “Manage connectors” 应能看到 `chinese-printer`。

日志路径：macOS `~/Library/Logs/Claude/mcp*.log`、Windows `%APPDATA%\Claude\logs\mcp*.log`、
Linux `~/.config/Claude/logs/mcp*.log`。

---

## 7. Claude Code（命令行）

```bash
claude mcp add --transport stdio chinese-printer \
  --env CHINESEPRINTER_HOST=192.168.10.114 \
  -- python -m chinese_printer_mcp.server
```

**注意 `--` 分隔符**：之后的内容才是启动命令及参数，之前的是 Claude Code 自己的选项。
若 `python` 不在 PATH，换成绝对路径。

| Scope | 命令 | 存储位置 | 共享 |
|---|---|---|---|
| local（默认） | `claude mcp add ... -- python -m ...` | `~/.claude.json`（项目条目下） | 否 |
| project | `claude mcp add --scope project ... -- python -m ...` | 项目根 `.mcp.json` | 是 |
| user | `claude mcp add --scope user ... -- python -m ...` | `~/.claude.json`（全局） | 否 |

团队共享用 `--scope project` 并把 `.mcp.json` 纳入版本控制。
验证：`claude mcp list` 或会话内 `/mcp`；移除：`claude mcp remove chinese-printer`。

> `--env` 和 server 名称之间必须还有别的选项（如 `--transport stdio`），否则 CLI 会把 server 名误当环境变量。

---

## 8. Cursor

| 范围 | 路径 |
|---|---|
| 全局 | `~/.cursor/mcp.json`（Windows：`%USERPROFILE%\.cursor\mcp.json`） |
| 仅当前项目 | `<项目根>/.cursor/mcp.json` |

也可在 **Settings → Cursor Settings → MCP** 中图形化添加，会写入同一文件。

```json
{
  "mcpServers": {
    "chinese-printer": {
      "command": "C:/Users/<你>/.venv/Scripts/python.exe",
      "args": ["-m", "chinese_printer_mcp.server"],
      "env": { "CHINESEPRINTER_HOST": "192.168.10.114" }
    }
  }
}
```

保存后在 MCP 设置页确认状态为 connected；失败时点 “View Logs” 查看 stderr。

---

## 9. Cline（VS Code 扩展）

Cline 扩展 → 右上角齿轮 **Manage MCP Servers** → **Configure MCP Servers**，
打开 `cline_mcp_settings.json` 并加入：

```json
{
  "mcpServers": {
    "chinese-printer": {
      "command": "C:/Users/<你>/.venv/Scripts/python.exe",
      "args": ["-m", "chinese_printer_mcp.server"],
      "env": { "CHINESEPRINTER_HOST": "192.168.10.114" },
      "autoApprove": ["capture_screen", "get_status"]
    }
  }
}
```

`autoApprove` 可选：把只读工具设为自动批准。`run_sequence` 涉及真实键鼠操作，
**不建议**加入自动批准。

配置文件路径：Windows `%APPDATA%\Code\User\globalStorage\saoudrizwan.claude-dev\settings\cline_mcp_settings.json`；
macOS `~/Library/Application Support/Code/User/globalStorage/saoudrizwan.claude-dev/settings/cline_mcp_settings.json`。

---

## 10. Continue

在 `~/.continue/config.yaml` 中加入：

```yaml
mcpServers:
  - name: chinese-printer
    command: C:/Users/<你>/.venv/Scripts/python.exe
    args:
      - -m
      - chinese_printer_mcp.server
    env:
      CHINESEPRINTER_HOST: 192.168.10.114
```

也可在扩展设置页 “MCP servers” 中图形化添加。保存后重启 IDE。

---

## 11. OpenAI Codex CLI

编辑 `~/.codex/config.toml`：

```toml
[mcp_servers.chinese-printer]
command = "python"
args = ["-m", "chinese_printer_mcp.server"]

[mcp_servers.chinese-printer.env]
CHINESEPRINTER_HOST = "192.168.10.114"
CHINESEPRINTER_PORT = "8849"
```

Windows 上把 `command` 换成绝对路径。验证：`codex mcp list` 或会话内 `/mcp`。

---

## 12. 自研 harness / Open Interpreter（Python SDK）

```python
import asyncio, os
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    params = StdioServerParameters(
        command="python",
        args=["-m", "chinese_printer_mcp.server"],
        env={**os.environ, "CHINESEPRINTER_HOST": "192.168.10.114"},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print((await session.call_tool("get_status", {})).content)
            shot = await session.call_tool("capture_screen", {"scale": 0.5})
            print(shot.content)  # 含 image 块
            await session.call_tool("run_sequence", {
                "actions": [{"t": "key", "keys": ["ctrl", "s"]}]})

asyncio.run(main())
```

---

## 13. 通用故障排查

按出现频率排序：

| 现象 | 原因与处理 |
|---|---|
| **服务器显示红色 / 启动失败** | 90% 是 Python 路径问题。GUI 工具不继承 PATH，必须用绝对路径（见 0.3）。在终端手动运行 `python -m chinese_printer_mcp.server` 看是否报错 |
| **`无法连接设备`** | 设备未上电或 IP 不对。执行 `curl http://<IP>:8849/health` 验证；确认 `CHINESEPRINTER_HOST` 已设置 |
| **`ModuleNotFoundError: chinese_printer_mcp`** | 包未安装或装在了另一个 Python 环境。用配置里那个 Python 手动执行 `python -m pip install -e mcp-server` |
| **`mcp` 版本冲突** | `mcp` 2.x 不兼容。执行 `pip install "mcp>=1.2.0,<2"` 降级 |
| **WorkBuddy 设置页已启用但未连接** | 到「我的 MCP」查看是否「需要认证」或连接失败，点「重新连接」；`env` 值不会做变量展开，确认写的是真实 IP |
| **工具列表出现但截图失败** | 目标机 HDMI 无信号/休眠时 `/capture` 返回 503。唤醒目标机、确认 HDMI 线连接后再试 |
| **光标点击偏移** | 目标机系统设置里关闭 Windows「提高指针精确度」；确认 NumLock 开启（Alt 码输入依赖数字小键盘） |
| **改了配置不生效** | 完全退出 AI 工具进程后重启（不是关窗口）；Claude Code 用 `claude mcp list`、WorkBuddy 用「我的 MCP」确认已加载 |
| **中文输入乱码** | 在 `run_sequence` 的 `type` 动作指定 `enc`（`gbk`/`unicode`/`mdwin`），使编码与目标机代码页一致 |

### 验证清单（接入后逐项确认）

1. `get_status` 返回 `ok: true`，`capture_available` / `mouse_available` / `keyboard_available` 均为 `true`。
2. `capture_screen` 返回一张可辨识的桌面截图。
3. `run_sequence` 执行一个安全动作（如 `{"t":"wait","ms":300}`）返回 `ok: true`。
4. 真实键鼠动作前，确认目标 PC 已开启 NumLock、关闭指针精确度加速。

---

## 14. 5 个工具速查

| 工具 | 用途 | 关键参数 |
|---|---|---|
| `capture_screen` | 截取目标机屏幕 | `scale` 0.1–1.0、`quality` 30–95 |
| `run_sequence` | 执行键鼠动作序列 | `actions`（≤2000）、`timeout_s` |
| `stop_sequence` | 停止正在执行的序列 | 无 |
| `get_status` | 查看设备/通道状态 | 无 |
| `set_config` | 运行时改设备地址等配置 | `host`、`port` 等 |

动作类型：`move`、`click`、`doubleclick`、`drag`、`scroll`、`type`、`key`、
`key_down`、`key_up`、`wait`。坐标以 `capture_screen` **原图**像素为准。
