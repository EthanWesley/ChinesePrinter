"""HTTP client for the :8849 automation channel (and :8848 busy probe)."""

from __future__ import annotations

import httpx
import shutil
import subprocess

from .config import Config


class DeviceError(RuntimeError):
    """Raised when the device is unreachable or returns an error."""


class DeviceClient:
    def __init__(self, cfg: Config, timeout: float = 30.0, transport: httpx.BaseTransport | None = None):
        self.cfg = cfg
        self.timeout = timeout
        self._transport = transport

    # ---- helpers ----
    def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            with httpx.Client(
                timeout=kwargs.pop("timeout", self.timeout), transport=self._transport
            ) as client:
                return client.request(method, url, **kwargs)
        except httpx.ConnectError as exc:
            raise DeviceError(
                f"无法连接设备 {url}：{exc}。请确认设备已上电、与 PC 同网段，"
                "并用 set_config(host=...) 设置正确地址。"
            ) from exc
        except httpx.TimeoutException as exc:
            raise DeviceError(f"请求超时：{url}") from exc

    def _json(self, response: httpx.Response) -> dict:
        try:
            data = response.json()
        except ValueError as exc:
            raise DeviceError(f"设备返回了非 JSON 响应 (HTTP {response.status_code})") from exc
        if not isinstance(data, dict):
            raise DeviceError("设备返回了意外的 JSON 结构")
        return data

    # ---- endpoints ----
    def health(self) -> dict:
        response = self._request("GET", f"{self.cfg.base_url}/health", timeout=8.0)
        if response.status_code != 200:
            raise DeviceError(f"/health 返回 HTTP {response.status_code}")
        return self._json(response)

    def capture(self, warmup: int = 3) -> tuple[bytes, dict]:
        if self.cfg.capture_backend == "webstream":
            return self._capture_webstream()
        if self.cfg.capture_backend != "device":
            raise DeviceError("未知截图后端，请选择 webstream 或 device")
        response = self._request(
            "GET", f"{self.cfg.base_url}/capture", params={"warmup": warmup}, timeout=30.0
        )
        if response.status_code != 200:
            detail = ""
            try:
                detail = response.json().get("detail", "")
            except ValueError:
                pass
            raise DeviceError(
                f"抓取失败 (HTTP {response.status_code}) {detail}".strip()
            )
        headers = {
            "width": _int(response.headers.get("x-frame-width")),
            "height": _int(response.headers.get("x-frame-height")),
            "format": response.headers.get("x-frame-format", ""),
            "backend": response.headers.get("x-frame-backend", ""),
        }
        if not response.content:
            raise DeviceError("抓取返回了空响应体")
        return response.content, headers

    def _capture_webstream(self) -> tuple[bytes, dict]:
        """Decode one frame on this PC; never invoke the disruptive V4L2 fallback."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise DeviceError("电脑上找不到 ffmpeg，无法从 KVM 视频流安全截图")
        try:
            proc = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "h264",
                 "-i", f"http://{self.cfg.host}/video/stream", "-frames:v", "1",
                 "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=max(1, self.cfg.capture_timeout_s),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise DeviceError(f"KVM 视频流截图超时（{self.cfg.capture_timeout_s} 秒）；未切换到占用采集设备的后端") from exc
        except OSError as exc:
            raise DeviceError(f"无法启动 ffmpeg: {exc}") from exc
        if proc.returncode or not proc.stdout:
            raise DeviceError("无法从 KVM 视频流取得画面；未切换到占用采集设备的后端")
        return proc.stdout, {"width": 0, "height": 0, "format": "mjpeg", "backend": "webstream"}

    def post_sequence(self, lines: list[str]) -> dict:
        body = ("\n".join(lines) + "\n").encode("ascii")
        response = self._request(
            "POST",
            f"{self.cfg.base_url}/seq",
            content=body,
            headers={"Content-Type": "text/plain; charset=ascii"},
            timeout=10.0,
        )
        data = self._json(response)
        if response.status_code != 200 or not data.get("ok"):
            raise DeviceError(data.get("msg") or f"/seq 返回 HTTP {response.status_code}")
        return data

    def mouse_rpc(self, method: str, params: dict) -> None:
        """Use the KVM web service's native absolute HID report endpoint."""
        response = self._request(
            "POST", f"http://{self.cfg.host}/api/rpc",
            json={"jsonrpc": "2.0", "method": method, "params": params, "id": 1},
            headers={"X-Session-ID": "chinese-printer-mcp"}, timeout=8.0,
        )
        if response.status_code != 200:
            raise DeviceError(f"KVM 鼠标接口返回 HTTP {response.status_code}")
        data = self._json(response)
        if data.get("id") != 1 or data.get("error"):
            raise DeviceError(f"KVM 鼠标接口错误: {data.get('error', '响应无效')}")

    def stop(self) -> dict:
        response = self._request("POST", f"{self.cfg.base_url}/stop", timeout=8.0)
        return self._json(response)

    def abort(self) -> dict:
        response = self._request("POST", f"{self.cfg.base_url}/abort", timeout=8.0)
        return self._json(response)

    def probe(self) -> dict:
        response = self._request("GET", f"{self.cfg.base_url}/probe", timeout=20.0)
        return self._json(response)

    def typewriter_busy(self) -> bool:
        """True when the :8848 typewriter is typing (best-effort, never raises)."""
        try:
            response = self._request(
                "GET", f"{self.cfg.typewriter_url}/api/health", timeout=4.0
            )
            if response.status_code != 200:
                return False
            return bool(self._json(response).get("busy"))
        except DeviceError:
            return False


def _int(value: str | None) -> int:
    try:
        return int(value) if value is not None else 0
    except ValueError:
        return 0
