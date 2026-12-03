# chinese-printer-mcp

把 Luckfox Pico KVM 暴露成 MCP 工具：AI 通过 HDMI 采集看目标机屏幕，通过 USB HID 模拟鼠标键盘。

```
AI harness ──MCP stdio──▶ python -m chinese_printer_mcp.server
                            │ HTTP :8849 (/health /capture /seq /stop /abort /probe)
                            ▼
                    Luckfox Pico KVM (automation_server.sh)
                            │ USB HID (hidg)      │ HDMI 采集 (V4L2)
                            ▼                     ▼
                                         目标 PC
```

设备端只执行原始 HID 报告；文本→Alt 码、绝对坐标→相对位移、分块与轮询都在 PC 侧完成。

## 前置条件

- Python ≥ 3.10。
- 设备已装本仓库固件与脚本（在设备上 `sudo sh install.sh` 部署/更新），`automation_server.sh` 在 :8849 运行；先 `curl http://<设备IP>:8849/health` 确认。
- 设备与鼠标配置应根据实际硬件设置；通过 `get_status` 和设备 `/probe` 查看当前值。
- 默认在运行 MCP 的电脑上用 `ffmpeg` 解码 KVM 的 HTTP H.264 视频流；请确保 `ffmpeg` 位于 PATH。视频流不可用时截图会超时返回错误，不自动占用采集设备。
- 目标 PC 开启 NumLock（Alt 码依赖数字小键盘）。使用相对鼠标时还需调整目标机指针速度和加速；绝对鼠标不依赖这些设置。
- HDMI 采集线与 USB HID 线已接好，且目标机 HDMI 输出必须处于激活状态；休眠/无信号时 `/capture` 会返回 503。

## 安装

设备端原有一键安装/更新命令保持不变，在 KVM 设备上运行：

```sh
curl -fsSL https://raw.githubusercontent.com/EthanWesley/ChinesePrinter/main/remote_install.sh | sudo sh
```

该命令更新设备上的服务；MCP 是运行在电脑上的独立 Python 包，需要在电脑上使用
与 MCP 配置相同的 Python 安装或升级（需已安装 Git）：

```sh
python -m pip install --upgrade "git+https://github.com/EthanWesley/ChinesePrinter.git@main#subdirectory=mcp-server"
```

若配置通过 `cwd` 直接运行源码，需更新该源码目录或改用已安装的包。完成后重启 MCP 客户端。
默认视频流截图还需要电脑上的 `ffmpeg` 可通过 PATH 找到。

在仓库根目录执行（PyPI 慢或不可达时加 `-i https://pypi.tuna.tsinghua.edu.cn/simple`）：

```bash
pip install -e mcp-server
```

不想装成包时只装依赖（与 `pyproject.toml` 一致）：

```bash
pip install "mcp>=1.2.0,<2" "httpx>=0.27" "pillow>=10.0" "pydantic>=2.6"
```

> `mcp` 2.x 将 `FastMCP` 重命名为 `MCPServer`，与本服务器不兼容，必须锁 `<2`。

## 配置

默认读取 `~/.chinese-printer-mcp.json`，模板见 `mcp-server/config.json.example`：

```bash
cp mcp-server/config.json.example ~/.chinese-printer-mcp.json
```

三种方式，优先级为 默认值 < 配置文件 < 环境变量：

1. 编辑配置文件的 `host`（默认 `chinese-printer.local`）。
2. 环境变量 `CHINESEPRINTER_HOST`、`CHINESEPRINTER_PORT`、`CHINESEPRINTER_TYPEWRITER_PORT`；`CHINESEPRINTER_CONFIG` 可指定其它配置文件路径。
3. 运行中调用 `set_config(host=..., port=...)`，立即生效并写回配置文件。

确认连接：`get_status` 返回 `ok: true`，检查 `capture_available` / `mouse_available` / `keyboard_available` 与 `screen`。

推荐在支持 Luckfox KVM 网页 `absMouseReport` 的设备上调用
`set_config(mouse_backend="kvm_rpc")`，后续序列使用网页服务的绝对 HID 报告，
不需修改设备固件。默认 `relative` 保持旧设备兼容；配置写入本机配置文件，
已运行的其他 MCP 进程需重新启动才能读取新配置。KVM 网页服务必须可访问且支持此接口。
绝对坐标针对目标机显示区域归一化；多显示器、显示缩放、画面变化与模型识别错误
仍需现场核对。一次序列的首次点击必须提供坐标；横向滚动和跨鼠标动作按住键盘
暂不支持。网页鼠标通道与其他客户端没有跨进程事务锁，执行期间应避免其他人操作。

旧版 `mouse_assume_absolute` 依赖设备端 `MOUSE_ABSOLUTE` 和具体 HID 描述符及报告格式；
仅两端开关一致不足以保证点击正确，请勿把它当作 `kvm_rpc` 的替代方案。

## 接入 harness

> 面向终端用户的 MCP 配置教程见 [`docs/mcp-client-setup.md`](../docs/mcp-client-setup.md)。
> 国产 Agent 优先：WorkBuddy / CodeBuddy、通义灵码、Trae、Cherry Studio 等；
> 另含 Claude Desktop / Code、Cursor、Cline、Continue、Codex、Open Interpreter，
> 以及各系统配置路径、Python 绝对路径要点与排错清单。

stdio 启动命令（FastMCP 默认 stdio）：

```bash
python -m chinese_printer_mcp.server   # 安装后也可用入口 chinese-printer-mcp
```

通用 MCP JSON（Cline / Claude Desktop 类客户端；示例，按你的 harness 文档调整键名）：
```json
{
  "mcpServers": {
    "chinese-printer": {
      "command": "python",
      "args": ["-m", "chinese_printer_mcp.server"],
      "env": {"CHINESEPRINTER_HOST": "192.168.1.50", "CHINESEPRINTER_PORT": "8849"}
    }
  }
}
```

Codex CLI 的 `~/.codex/config.toml`（示例，按你的版本文档调整）：

```toml
[mcp_servers.chinese-printer]
command = "python"
args = ["-m", "chinese_printer_mcp.server"]

[mcp_servers.chinese-printer.env]
CHINESEPRINTER_HOST = "192.168.1.50"
CHINESEPRINTER_PORT = "8849"
```

用官方 `mcp` Python SDK 直接驱动（Open Interpreter 或自研 harness）：

```python
import asyncio, os
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    params = StdioServerParameters(
        command="python", args=["-m", "chinese_printer_mcp.server"],
        env={**os.environ, "CHINESEPRINTER_HOST": "192.168.1.50"})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print((await session.call_tool("get_status", {})).content)
            shot = await session.call_tool("capture_screen", {"scale": 0.5, "quality": 75})
            print(shot.content)  # 含 image 块
            print((await session.call_tool("run_sequence", {
                "actions": [{"t": "key", "keys": ["ctrl", "s"]}]})).content)

asyncio.run(main())
```

## 工具速查

| 工具 | 参数 | 返回 |
|---|---|---|
| `capture_screen` | `scale` 0.1–1.0（默认 0.5）、`quality` 30–95（默认 75） | JPEG 图像块；最长边上限 1600px |
| `run_sequence` | `actions`（≤2000 个）、`timeout_s`（默认 120） | `ok` / `steps_total` / `steps_done` / `failed_step` / `error` / `elapsed_ms` |
| `stop_sequence` | 无 | `ok`、`stopped`: `graceful` 或 `aborted` |
| `get_status` | 无 | 忙闲、采集/鼠标/键盘可用性、分辨率、光标假设、当前配置 |
| `set_config` | `host` / `port` / `mouse_assume_absolute` / `rehome_before_first_move` / `poll_interval_ms` | 新配置与写入路径 |

动作类型：`move`、`click`、`doubleclick`、`drag`、`scroll`、`type`、`key`、`key_down`、`key_up`、`wait`。未知类型或非法字段会整单拒绝并报出下标。

填表示例（点击 → 输入 → Tab 循环 → 保存 → 截图验证）：

```json
[
  {"t": "click", "x": 420, "y": 310},
  {"t": "type", "text": "张三"},
  {"t": "key", "keys": ["tab"]},
  {"t": "type", "text": "13800000000"},
  {"t": "key", "keys": ["tab"]},
  {"t": "type", "text": "2026-11-17"},
  {"t": "key", "keys": ["ctrl", "s"]},
  {"t": "wait", "ms": 500}
]
```

`type` 用 Alt 码逐字符输入，`enc` 可选 `auto`（默认，有 GBK 表时用 `gbk`）/`gbk`/`unicode`/`mdwin`/`ekingsoft`/`ascii`/`base64`，目标机代码页与输入法需与所选编码匹配。`scroll` 的 `dy` 为正表示向上。

鑫忆 eKingsoft、部分运邦病历系统可尝试 `{"t":"type","text":"中文","enc":"ekingsoft"}`。
该模式按微信端规则把 GBK 双字节各自转为一个 Alt 码，ASCII 也参与同样的转换；
不发送微信端设备专用的 18/19 标记。与微信端一致，换行和制表符等 ASCII 控制字符也会转成编码值；
需要真正换行或切换字段时，请使用独立的 `key` 动作（如 `enter`、`tab`）。实际兼容性需在目标系统验证。

## 坐标与鼠标

- `x`/`y` 是 `capture_screen` 原图像素坐标（左上角原点），与 `run_sequence` 一致；返回图会按 `scale` 缩小（最长边另有 1600px 上限），换算后再填：`原图坐标 = 图中坐标 ÷ 实际缩放比`。
- 设备鼠标是相对位移 gadget：PC 侧维护假想光标位置，单次移动按 127px 分段。
- 若 probe 显示鼠标 gadget 为绝对坐标（report descriptor 含 Absolute 位），两端都切到绝对模式（见「配置」），每条 `mabs` 直达目标点。
- 序列首个鼠标动作前默认 rehome（连续 `mmove -127 -127` 钉到左上角），人工动过鼠标后开新序列也能恢复。
- 仍漂移时先 `capture_screen` 确认界面，再重发失败点之后的动作；`failed_step` 之前的动作已生效，不要整段重放。

## 故障排查

| 现象 | 处理 |
|---|---|
| `无法连接设备` | 确认设备上电、同网段、`host` 正确；`curl http://<host>:8849/health` 直连验证 |
| `capture` 返回 503 | 目标机 HDMI 无信号/休眠时会超时；也可能无 `/dev/video*` 或 `capture` 二进制缺失。设备上跑 `curl :8849/capture -i` 看 `detail`，再跑 `sh probe_device.sh` |
| rkisp 节点卡死 | 不要改动 `CAPTURE_DEVICE`；真机必须使用 rkcif 直采 `/dev/video0`，`video11+` 在当前固件上 `STREAMON` 会内核 oops |
| 截图时 Web 视频中断或无信号 | 检查 MCP 的 `capture_backend`。推荐 `webstream`：在电脑端解码共享视频流，不调用设备 `/capture` 回退。若流无数据或设备报告无信号，截图会失败；需先恢复视频源，不能视为并行功能已验证。`device` 模式可能触发旧版设备的 V4L2 回退并中断网页画面 |

设备端新版本默认 `CAPTURE_ALLOW_V4L2_FALLBACK=0`、`CAPTURE_YIELD_KVM=0`，
Web 流出错时不会自动抢占采集设备。仅在明确需要直采并接受视频中断时配置
`CAPTURE_PREFER=v4l2`，必要时再设置 `CAPTURE_YIELD_KVM=1`。修改设备端源码不会
自动更新已安装的服务，需部署并重启后才生效。
| `mouse_available: false` | 没有 `/dev/hidg*` 鼠标 gadget，鼠标动作不生效，可先用键盘 |
| 409 通道忙 | `:8848` 打字机正在打字，或 `:8849` 自身在跑序列；先 `stop_sequence` 或等打字结束 |
| 乱码 / 无输入 | 检查目标机 NumLock、输入法与代码页，换 `type.enc`；Alt 码必须走数字小键盘 |
| 点击偏移 | 关闭「提高指针精确度」；分辨率变化后重新 `capture_screen`；重跑序列触发 rehome |
| 序列超时 | 调大 `timeout_s`，或拆成多段执行 |

## 测试

```bash
cd mcp-server && python -m pytest tests -q
```

真机连通性可跳过 MCP stdio 直接验证设备客户端：

```bash
CHINESEPRINTER_HOST=192.168.10.114 python -c \
  'from chinese_printer_mcp.config import load_config; from chinese_printer_mcp.device import DeviceClient; print(DeviceClient(load_config()).health())'
```

编码回归（与网页 JS 引擎逐字节一致），在仓库根目录：

```bash
node tests/encoding.test.cjs
```

# 批量填表：截图坐标与执行状态

先调用 `capture_screen`，然后将同一张返回图上的坐标直接用于
`run_sequence(actions=[...], coordinate_space="image")`。默认的 `screen`
坐标仍为原始屏幕像素；`image` 会依据最近截图的尺寸换算。
截图缩放只解决坐标比例；相对鼠标还受系统鼠标加速、指针速度影响，所有模式均受界面及焦点变化影响；
优先在确认焦点后使用 Tab 串联字段，并在填写后截图核对。切勿凭设备返回成功推断内容正确。

`steps_done` 是确认完整执行的动作数；`failed_step` 为可能未完成的动作索引。
某个动作可能已经部分执行。超时或连接错误还可能导致执行状态未知；先检查设备状态和界面，
不要自动重发。多段执行时 `lines_executed` 累计各段已确认的设备协议行数。
