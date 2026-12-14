"""Async transport for the browser. No network service is operated by this project."""

import asyncio
import io

from pyodide.ffi import create_proxy
from shixu_host import provider_request

from studio.base import Cancelled, dump, parse, require


class BufferedResponse(io.BytesIO):
    def __init__(self, data, content_type):
        super().__init__(data)
        self.content_type = content_type

    def getheader(self, name, default=""):
        return self.content_type if name.lower() == "content-type" else default


async def retry_pause(cancel, delay):
    for _ in range(int(delay * 10)):
        if cancel.is_set():
            return True
        await asyncio.sleep(0.1)
    return cancel.is_set()


async def send(connection, url, headers, body, cancel, reader, progress, *, timeout=None):
    from studio.transport import LIMIT, ProviderError

    profile = connection.profile
    suffix = url.removeprefix(profile["url"])
    require(suffix in {"/chat/completions", "/messages", "/embeddings"}, "接口与连接不匹配。")
    require(profile["url"] + suffix == url, "模型地址与已保存的连接不一致。")
    if cancel.is_set():
        raise Cancelled
    stopped = create_proxy(cancel.is_set)
    try:
        reply = parse(
            await provider_request(
                profile["id"], profile["revision"], suffix, dump(body), timeout or profile["timeout"], stopped
            )
        )
    except Exception as exc:
        raise ProviderError("浏览器无法完成模型请求，请检查 HTTPS 与跨域权限。", code="browser") from exc
    finally:
        stopped.destroy()
    if cancel.is_set() or reply.get("error") == "cancel":
        raise Cancelled
    if issue := reply.get("error"):
        labels = {
            "timeout": "模型请求超时，请检查网络或调整超时设置。",
            "network": "无法直连此模型。请核对地址、网络和 CORS 跨域权限，也可使用 Windows 本机版。",
            "oversize": "模型响应超过读取上限，已停止。",
            "changed": "模型连接已经改变，请确认配置后重试。",
            "secret": "检测到敏感内容，已阻止使用。",
        }
        raise ProviderError(labels.get(issue, "模型接口不可用。"), issue == "timeout", issue)
    status = reply["status"]
    if not 200 <= status < 300:
        label = {
            400: "检查模型与工具调用参数",
            401: "请核对 API 密钥与地域",
            403: "此账号没有使用权限",
            404: "请核对 Base URL 和模型 ID",
            422: "模型不支持该输出格式",
            429: "调用频率过高或额度不足",
        }.get(status, "服务暂时不可用")
        raise ProviderError(
            f"模型服务返回 HTTP {status}，{label}。", status in (408, 429, 500, 502, 503, 504), str(status)
        )
    raw = reply["text"].encode("utf8")
    require(len(raw) <= LIMIT, "响应超出上限。")
    try:
        return reader(BufferedResponse(raw, reply["type"]), progress)
    except (ProviderError, Cancelled):
        raise
    except Exception as exc:
        raise ProviderError("响应格式不符合要求，请检查接口协议。", code="format") from exc
