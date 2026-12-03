"""FastMCP server exposing the KVM automation channel to an AI agent.

Tools:
  capture_screen  – grab the target PC screen (returns a JPEG image block)
  run_sequence    – execute a list of mouse/keyboard actions
  stop_sequence   – graceful stop, escalating to abort
  get_status      – device availability, screen size, channel busy state
  set_config      – change device address / pointer behaviour

The device only executes primitive HID reports; all translation (text →
Alt codes, absolute → relative pointer motion, chunking) happens here.
"""

from __future__ import annotations

import io
import functools
import threading
import time

from mcp.server.fastmcp import FastMCP, Image
from PIL import Image as PILImage

from . import actions as action_mod
from .config import Config, load_config, save_config
from .device import DeviceClient, DeviceError
from .mouse import MouseState

MAX_CHUNK_BYTES = 32768
MAX_IMAGE_SIDE = 1600

mcp = FastMCP(
    "chinese-printer",
    instructions=(
        "控制一台 Luckfox Pico KVM：通过 HDMI 采集看目标机屏幕，通过 USB HID 模拟键鼠。\n"
        "典型流程：capture_screen 截图 → 规划动作 → run_sequence 执行 → 再截图验证。\n"
        "坐标使用截图原图的像素坐标（左上角为原点）。\n"
        "kvm_rpc 后端使用绝对鼠标；relative 后端受目标机鼠标速度和加速影响。"
    ),
)

CFG: Config = load_config()
DEVICE = DeviceClient(CFG)
MOUSE = MouseState(
    rehome=CFG.rehome_before_first_move, absolute=CFG.mouse_assume_absolute
)
SCREEN: dict[str, int] = {"width": 0, "height": 0}
IMAGE_SIZE: dict[str, int] = {"width": 0, "height": 0}
SEQUENCE_LOCK = threading.Lock()
STOP_REQUESTED = threading.Event()


# ---------------------------------------------------------------- helpers


def _sync_screen(width: int, height: int) -> None:
    if width > 0 and height > 0:
        SCREEN["width"], SCREEN["height"] = width, height
        MOUSE.set_screen(width, height)


def _ensure_screen() -> tuple[int, int]:
    """Screen size from the last capture, the device's last frame, or 1080p."""
    if SCREEN["width"] and SCREEN["height"]:
        return SCREEN["width"], SCREEN["height"]
    try:
        frame = DEVICE.health().get("capture", {}).get("last_frame") or {}
        width, height = int(frame.get("width") or 0), int(frame.get("height") or 0)
        if width and height:
            _sync_screen(width, height)
            return width, height
    except (DeviceError, TypeError, ValueError):
        pass
    _sync_screen(1920, 1080)
    return 1920, 1080


def _pack_chunks(steps: list[action_mod.Step]) -> list[list[str]]:
    """Split translated steps into ≤32 KB line batches (safe for the device)."""
    chunks: list[list[str]] = []
    current: list[str] = []
    size = 0
    for step in steps:
        for line in step.lines:
            cost = len(line) + 1
            if current and size + cost > MAX_CHUNK_BYTES:
                chunks.append(current)
                current, size = [], 0
            current.append(line)
            size += cost
    if current:
        chunks.append(current)
    return chunks


def _run_chunks(chunks: list[list[str]], timeout_s: int) -> dict:
    """Execute chunks sequentially, polling /health until each one finishes."""
    started = time.monotonic()
    deadline = started + timeout_s
    current_step = -1
    steps_done = 0
    lines_executed = 0
    executed = 0

    for chunk in chunks:
        if time.monotonic() > deadline:
            return {
                "ok": False,
                "error": f"序列执行超时（{timeout_s}s）",
                "steps_done": steps_done,
                "failed_step": max(current_step, 0),
            }
        try:
            DEVICE.post_sequence(chunk)
        except DeviceError as exc:
            return {"ok": False, "error": str(exc), "steps_done": steps_done,
                    "failed_step": max(current_step, 0), "execution_uncertain": True}
        executed += 1

        while True:
            time.sleep(max(CFG.poll_interval_ms, 50) / 1000.0)
            try:
                health = DEVICE.health()
            except DeviceError as exc:
                return {"ok": False, "error": str(exc), "steps_done": steps_done,
                        "failed_step": max(current_step, 0), "execution_uncertain": True}
            if not health.get("busy"):
                break
            if time.monotonic() > deadline:
                try:
                    DEVICE.stop()
                except DeviceError:
                    pass
                return {
                    "ok": False,
                    "error": f"序列执行超时（{timeout_s}s），停止状态待确认",
                    "steps_done": steps_done,
                    "failed_step": int(health.get("step", current_step)),
                    "execution_uncertain": True,
                }

        progress = max(0, min(int(health.get("progress") or 0), len(chunk)))
        for line in chunk[:progress]:
            if line.startswith("step "):
                current_step = int(line[5:])
                steps_done = max(steps_done, current_step)
        lines_executed += progress
        error = (health.get("last_error") or "").strip()
        if error or progress != len(chunk):
            failed = max(current_step, 0)
            return {
                "ok": False,
                "error": error or "设备提前停止，序列未执行完毕",
                "steps_done": steps_done,
                "failed_step": failed,
                "lines_executed": lines_executed,
            }

    elapsed_ms = int((time.monotonic() - started) * 1000)
    return {
        "ok": True,
        "steps_done": current_step + 1,
        "failed_step": None,
        "error": None,
        "lines_executed": lines_executed,
        "chunks": executed,
        "elapsed_ms": elapsed_ms,
    }


def _run_rpc_steps(steps: list[action_mod.Step], timeout_s: int) -> dict:
    """Interleave native keyboard batches with the KVM's absolute mouse RPC."""
    started = time.monotonic()
    deadline = started + timeout_s
    pending = []
    done = 0
    position = None
    buttons = 0
    lines_executed = 0

    def flush():
        nonlocal pending, done, lines_executed
        if not pending:
            return None
        if STOP_REQUESTED.is_set() or time.monotonic() >= deadline:
            return {"ok": False, "error": "序列已停止或超时", "steps_done": done,
                    "failed_step": pending[0].index}
        result = _run_chunks(_pack_chunks(pending), max(1, int(deadline - time.monotonic())))
        lines_executed += result.get("lines_executed", 0)
        if not result.get("ok"):
            return result
        done = pending[-1].index + 1
        pending = []
        return None

    mouse_kinds = {"move", "click", "doubleclick", "drag", "scroll"}
    try:
        for step in steps:
            if STOP_REQUESTED.is_set() or time.monotonic() >= deadline:
                return {"ok": False, "error": "序列已停止或超时", "steps_done": done, "failed_step": step.index}
            if step.kind not in mouse_kinds:
                pending.append(step)
                continue
            result = flush()
            if result:
                return result
            health = DEVICE.health()
            tw_busy = health.get("typewriter_busy")
            if tw_busy is None:
                tw_busy = DEVICE.typewriter_busy()
            if health.get("busy") or tw_busy:
                raise DeviceError("设备正忙，停止执行鼠标动作")
            for line in step.lines[1:]:
                if STOP_REQUESTED.is_set() or time.monotonic() >= deadline:
                    raise DeviceError("序列已停止或超时")
                parts = line.split()
                command = parts[0]
                if command == "mabs":
                    position = (int(parts[1]), int(parts[2]))
                    DEVICE.mouse_rpc("absMouseReport", {"x": position[0], "y": position[1], "buttons": buttons})
                elif command == "mbtn":
                    buttons = int(parts[1])
                    DEVICE.mouse_rpc("absMouseReport", {"x": position[0], "y": position[1], "buttons": buttons})
                elif command in ("mclick", "mdclick"):
                    for _ in range(2 if command == "mdclick" else 1):
                        buttons = int(parts[1])
                        DEVICE.mouse_rpc("absMouseReport", {"x": position[0], "y": position[1], "buttons": buttons})
                        time.sleep(0.04)
                        DEVICE.mouse_rpc("absMouseReport", {"x": position[0], "y": position[1], "buttons": 0})
                        buttons = 0
                        if command == "mdclick":
                            time.sleep(0.04)
                elif command == "wheel":
                    DEVICE.mouse_rpc("wheelReport", {"wheelY": int(parts[1]), "mouseMode": "absolute"})
                elif command == "wait":
                    if STOP_REQUESTED.wait(int(parts[1]) / 1000):
                        raise DeviceError("序列已停止")
                else:
                    raise DeviceError(f"不支持的绝对鼠标指令: {command}")
                lines_executed += 1
            done = step.index + 1
        result = flush()
        if result:
            return result
        return {"ok": True, "steps_done": done, "failed_step": None, "error": None,
                "lines_executed": lines_executed, "elapsed_ms": int((time.monotonic() - started) * 1000)}
    except DeviceError as exc:
        return {"ok": False, "error": str(exc), "steps_done": done,
                "failed_step": done, "lines_executed": lines_executed, "execution_uncertain": True}
    finally:
        if buttons and position is not None:
            try:
                DEVICE.mouse_rpc("absMouseReport", {"x": position[0], "y": position[1], "buttons": 0})
            except DeviceError:
                pass


# ---------------------------------------------------------------- tools


@mcp.tool()
def capture_screen(scale: float | None = None, quality: int | None = None):
    """截取目标电脑当前屏幕。

    返回 JPEG 图像（可直接查看）。坐标以原图分辨率为准，与 run_sequence 的
    x/y 一致；本工具返回的图可能已缩小，按比例换算后再填写坐标。

    Args:
        scale: 缩放比例（0.1–1.0），默认取配置 capture_scale（0.5）。
        quality: JPEG 质量（30–95），默认取配置 capture_quality（75）。
    """
    scale = CFG.capture_scale if scale is None else scale
    quality = CFG.capture_quality if quality is None else quality
    if not 0.1 <= scale <= 1.0:
        return "scale 必须在 0.1 到 1.0 之间"
    if not 30 <= quality <= 95:
        return "quality 必须在 30 到 95 之间"

    try:
        data, meta = DEVICE.capture()
    except DeviceError as exc:
        return (
            f"截图失败：{exc}\n"
            "请确认 KVM 网页画面及视频流可用；webstream 模式不会自动切换到设备直采。"
        )

    try:
        image = PILImage.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001 - 损坏帧直接反馈给模型
        return f"截图数据无法解码：{exc}"

    width, height = image.size
    _sync_screen(meta.get("width") or width, meta.get("height") or height)

    longest = max(width, height)
    target = min(int(longest * scale), MAX_IMAGE_SIDE)
    if target < longest:
        ratio = target / longest
        image = image.resize(
            (max(1, int(width * ratio)), max(1, int(height * ratio))),
            PILImage.LANCZOS,
        )

    IMAGE_SIZE.update(width=image.width, height=image.height)

    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=quality, optimize=True)
    return Image(data=buffer.getvalue(), format="jpeg")


def _serial_sequence(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        if not SEQUENCE_LOCK.acquire(blocking=False):
            return {"ok": False, "error": "已有序列正在执行", "steps_done": 0, "failed_step": 0}
        STOP_REQUESTED.clear()
        try:
            return fn(*args, **kwargs)
        finally:
            SEQUENCE_LOCK.release()
    return wrapped


@mcp.tool()
@_serial_sequence
def run_sequence(actions: list[dict], timeout_s: int | None = None, coordinate_space: str = "screen") -> dict:
    """执行一组鼠标/键盘动作（顺序执行，失败时报告具体步骤）。

    坐标默认是原图像素；coordinate_space="image" 时使用最近一次截图返回图像的像素坐标。
    图像坐标仅做尺寸换算，不能校正鼠标加速或目标机界面变化。动作类型：
      {"t":"move","x":100,"y":200}
      {"t":"click","x":100,"y":200,"button":"left"}     # x/y 省略则原地点击
      {"t":"doubleclick","x":100,"y":200}
      {"t":"drag","from":{"x":10,"y":10},"to":{"x":300,"y":300}}
      {"t":"scroll","dy":-3,"x":500,"y":400}            # dy 正=向上
      {"t":"type","text":"张三","enc":"ekingsoft"}       # 鑫忆/运邦编码；默认 auto
      {"t":"key","keys":["ctrl","s"]}                   # 组合键
      {"t":"key_down","keys":["shift"]} / {"t":"key_up","keys":["shift"]}
      {"t":"wait","ms":300}

    批量填表的推荐模式：click 单元格 → type 文本 → key ["tab"] → …，
    完成后再次 capture_screen 验证。返回 ok/steps_done/failed_step/error。

    Args:
        actions: 动作列表（最多 2000 个）；type 的 enc 可选 auto、gbk、unicode、mdwin、ekingsoft、ascii、base64。
        timeout_s: 整体超时秒数，默认取配置 default_timeout_s（120）。
        coordinate_space: screen（原图）或 image（最近截图返回图）。
    """
    timeout_s = CFG.default_timeout_s if timeout_s is None else timeout_s
    if coordinate_space not in ("screen", "image"):
        return {"ok": False, "error": "coordinate_space 必须为 screen 或 image", "steps_done": 0, "failed_step": 0}
    if coordinate_space == "image":
        if not isinstance(actions, list):
            return {"ok": False, "error": "actions must be a non-empty list", "steps_done": 0, "failed_step": 0}
        if not all(IMAGE_SIZE.values()) or not all(SCREEN.values()):
            return {"ok": False, "error": "image 坐标需要先调用 capture_screen", "steps_done": 0, "failed_step": 0}
        import copy
        actions = copy.deepcopy(actions)
        for index, action in enumerate(actions):
            if not isinstance(action, dict):
                continue
            for point in (action, action.get("from"), action.get("to")):
                if not isinstance(point, dict) or "x" not in point or "y" not in point:
                    continue
                x, y = point["x"], point["y"]
                if not isinstance(x, int) or not isinstance(y, int) or not (0 <= x < IMAGE_SIZE["width"] and 0 <= y < IMAGE_SIZE["height"]):
                    return {"ok": False, "error": f"actions[{index}] 坐标超出截图范围", "steps_done": 0, "failed_step": index}
                point["x"] = round(x * (SCREEN["width"] - 1) / max(IMAGE_SIZE["width"] - 1, 1))
                point["y"] = round(y * (SCREEN["height"] - 1) / max(IMAGE_SIZE["height"] - 1, 1))
    try:
        validated = action_mod.validate_actions(actions)
    except action_mod.ActionError as exc:
        return {"ok": False, "error": str(exc), "steps_done": 0, "failed_step": 0}

    try:
        health = DEVICE.health()
    except DeviceError as exc:
        return {"ok": False, "error": str(exc), "steps_done": 0, "failed_step": 0}

    typewriter_busy = health.get("typewriter_busy")
    if typewriter_busy is None:
        typewriter_busy = DEVICE.typewriter_busy()
    if typewriter_busy:
        return {
            "ok": False,
            "error": "打字机通道（:8848）正在打字，两个通道不能同时操作目标机",
            "steps_done": 0,
            "failed_step": 0,
        }
    if health.get("busy"):
        return {"ok": False, "error": "自动化通道正在执行", "steps_done": 0, "failed_step": 0}

    # 鼠标 gadget 缺失时在翻译前就拒绝，避免序列执行到一半才失败
    mouse_actions = {"move", "click", "doubleclick", "drag", "scroll"}
    if any(action.t in mouse_actions for action in validated) and not health.get(
        "mouse", {}
    ).get("available"):
        return {
            "ok": False,
            "error": "设备未检测到鼠标 gadget（mouse.available=false）。"
            "请用 get_status 查看，或在设备上运行 probe_device.sh 确认 /dev/hidg* 配置；"
            "仅键盘动作（type/key/wait）仍可执行。",
            "steps_done": 0,
            "failed_step": 0,
        }

    rpc_mouse = CFG.mouse_backend == "kvm_rpc" and any(a.t in mouse_actions for a in validated)
    if rpc_mouse:
        positioned = False
        for index, action in enumerate(validated):
            if action.t in {"key_down", "key_up"}:
                return {"ok": False, "error": "绝对鼠标混合序列暂不支持跨动作按住键盘按键", "steps_done": 0, "failed_step": index}
            if action.t == "scroll" and action.dx:
                return {"ok": False, "error": "绝对鼠标接口不支持水平滚动", "steps_done": 0, "failed_step": index}
            if action.t in {"move", "drag"} or (action.t in {"click", "doubleclick", "scroll"} and action.x is not None):
                positioned = True
            if action.t in {"click", "doubleclick"} and not positioned:
                return {"ok": False, "error": "绝对鼠标序列的首次点击需要坐标", "steps_done": 0, "failed_step": index}

    _ensure_screen()
    if CFG.rehome_before_first_move:
        MOUSE.forget_cursor()  # 每个序列首个鼠标动作前重新归位，消除人工移动造成的漂移
    MOUSE.absolute = rpc_mouse or CFG.mouse_assume_absolute
    translator = action_mod.Translator(MOUSE)
    try:
        steps = translator.translate(validated)
    except action_mod.ActionError as exc:
        MOUSE.forget_cursor()
        return {"ok": False, "error": str(exc), "steps_done": 0, "failed_step": 0}

    if rpc_mouse:
        result = _run_rpc_steps(steps, max(5, timeout_s))
    else:
        result = _run_chunks(_pack_chunks(steps), max(5, timeout_s))
    result["steps_total"] = len(steps)
    if not result.get("ok"):
        MOUSE.forget_cursor()
        result.setdefault("steps_done", 0)
        result["hint"] = (
            "失败动作可能部分生效，连接中断时后续动作也可能仍在执行；"
            "先检查设备状态并截图确认，切勿盲目重发。"
        )
    return result


@mcp.tool()
def stop_sequence() -> dict:
    """停止当前序列。先请求行边界停止，20 秒内未停则强制中止并释放所有按键。"""
    STOP_REQUESTED.set()
    try:
        DEVICE.stop()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            time.sleep(0.3)
            if not DEVICE.health().get("busy"):
                return {"ok": True, "stopped": "graceful"}
        DEVICE.abort()
        return {"ok": True, "stopped": "aborted"}
    except DeviceError as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def get_status() -> dict:
    """查看设备状态：通道是否忙、截图/鼠标/键盘是否可用、屏幕分辨率、当前配置。"""
    try:
        health = DEVICE.health()
    except DeviceError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "device_config": {"host": CFG.host, "port": CFG.port},
        }

    frame = health.get("capture", {}).get("last_frame") or {}
    if frame.get("width") and frame.get("height"):
        _sync_screen(int(frame["width"]), int(frame["height"]))

    return {
        "ok": True,
        "busy": bool(health.get("busy")),
        "progress": health.get("progress", 0),
        "total": health.get("total", 0),
        "step": health.get("step", -1),
        "last_error": health.get("last_error", ""),
        "capture_available": bool(health.get("capture", {}).get("available")),
        "capture_backend": health.get("capture", {}).get("prefer"),
        "capture_format": frame.get("format"),
        "mouse_available": bool(health.get("mouse", {}).get("available")),
        "mouse_device": health.get("mouse", {}).get("device", ""),
        "keyboard_available": bool(health.get("keyboard", {}).get("available")),
        "typewriter_busy": bool(health.get("typewriter_busy")),
        "screen": {
            "width": SCREEN["width"] or frame.get("width") or 0,
            "height": SCREEN["height"] or frame.get("height") or 0,
        },
        "cursor": list(MOUSE.cursor) if MOUSE.cursor else None,
        "device_config": {
            "host": CFG.host,
            "port": CFG.port,
            "typewriter_port": CFG.typewriter_port,
            "mouse_assume_absolute": CFG.mouse_assume_absolute,
            "mouse_backend": CFG.mouse_backend,
            "capture_backend": CFG.capture_backend,
            "capture_timeout_s": CFG.capture_timeout_s,
            "rehome_before_first_move": CFG.rehome_before_first_move,
        },
    }


@mcp.tool()
def set_config(
    host: str | None = None,
    port: int | None = None,
    mouse_assume_absolute: bool | None = None,
    rehome_before_first_move: bool | None = None,
    poll_interval_ms: int | None = None,
    mouse_backend: str | None = None,
    capture_backend: str | None = None,
    capture_timeout_s: int | None = None,
) -> dict:
    """修改并持久化设备配置（写入 ~/.chinese-printer-mcp.json）。

    Args:
        host: 设备地址，如 192.168.1.50。
        port: 自动化通道端口（默认 8849）。
        mouse_assume_absolute: 鼠标 gadget 为绝对坐标设备时设为 true（罕见）。
        rehome_before_first_move: 每个序列首个鼠标动作前把指针归位到左上角。
        poll_interval_ms: 轮询 /health 的间隔（默认 300ms）。
        mouse_backend: relative（原有设备通道）或 kvm_rpc（设备网页绝对坐标接口）。
        capture_backend: webstream（电脑端解码视频流）或 device（设备直采，可能中断画面）。
        capture_timeout_s: 视频流截图最长等待时间，范围 1–30 秒。
    """
    if mouse_backend is not None and mouse_backend not in ("relative", "kvm_rpc"):
        return {"ok": False, "error": "mouse_backend 必须为 relative 或 kvm_rpc"}
    if capture_backend is not None and capture_backend not in ("webstream", "device"):
        return {"ok": False, "error": "capture_backend 必须为 webstream 或 device"}
    if capture_timeout_s is not None and not 1 <= capture_timeout_s <= 30:
        return {"ok": False, "error": "capture_timeout_s 必须在 1–30 秒之间"}
    CFG.update(
        host=host,
        port=port,
        mouse_assume_absolute=mouse_assume_absolute,
        rehome_before_first_move=rehome_before_first_move,
        poll_interval_ms=poll_interval_ms,
        mouse_backend=mouse_backend,
        capture_backend=capture_backend,
        capture_timeout_s=capture_timeout_s,
    )
    MOUSE.rehome = CFG.rehome_before_first_move
    MOUSE.absolute = CFG.mouse_assume_absolute
    MOUSE.forget_cursor()  # 地址/行为变化后位置假设失效
    path = save_config(CFG)
    return {"ok": True, "config": CFG.to_dict(), "saved_to": str(path)}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
