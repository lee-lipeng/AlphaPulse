"""AlphaPulse 对外暴露的标准量化 MCP Server（JSON-RPC 2.0 协议，兼容 2024-11-05 / 2025-03-26）。

核心升级：
1. 与内部 AI 助手共享唯一事实源 `AlphaPulseToolRegistry`：仅发布明确允许 MCP 访问的只读操作；
2. 完整实现 MCP 三大原语：
   - **Tools** (`tools/list` / `tools/call`)：返回标准 `content` 文本与现代 `structuredContent`；
   - **Resources** (`resources/list` / `resources/templates/list` / `resources/read`)：URI 直读市场全景、连板情绪、个股档案与任意页面快照；
   - **Prompts** (`prompts/list` / `prompts/get`)：内置个股深度研判、连板复盘、每日简报与持仓体检四套投研 Prompt 模板；
3. 兼容 JSON-RPC 2.0 通知帧（`notifications/initialized` 等）与批处理数组，支持 Streamable HTTP 与 stdio 双传输通道。
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

from app import __version__
from app.tools.registry import AlphaPulseToolRegistry

if TYPE_CHECKING:
    from app.container import AppContainer

MCP_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")


# 静态只读 MCP Resources（映射到对应数据工具）
MCP_RESOURCE_TEMPLATES: list[dict[str, Any]] = []

MCP_PROMPTS = [{
    "name": "deep_stock_analysis", "description": "按获授权的行情与指标生成分析",
    "arguments": [{"name": "symbol", "description": "证券代码", "required": True}],
}]


class AlphaPulseMcpServer:
    """AlphaPulse 标准 MCP JSON-RPC 2.0 协议分发器（共享统一 ToolRegistry）。"""

    def __init__(
        self,
        container: AppContainer,
        registry: AlphaPulseToolRegistry | None = None,
    ) -> None:
        self._c = container
        if registry is not None:
            self._registry = registry
        elif getattr(container, "tool_registry", None) is not None:
            self._registry = container.tool_registry
        else:
            # 兼容测试或轻量容器未预先挂载 tool_registry 的场景（延迟导入避免循环依赖）
            from app.tools.builtin import register_builtin_tools

            reg = AlphaPulseToolRegistry(container)
            register_builtin_tools(reg)
            self._registry = reg

    @property
    def registry(self) -> AlphaPulseToolRegistry:
        return self._registry

    def list_tools(self) -> list[dict[str, Any]]:
        """返回标准 MCP 工具定义列表。"""
        return self._registry.to_mcp_tools()

    def list_resources(self) -> list[dict[str, Any]]:
        return [{"uri": "alphapulse://operations/" + t["name"], "name": t["annotations"]["title"],
                 "description": t["description"], "mimeType": "application/json"}
                for t in self.list_tools() if not t["inputSchema"].get("required")]

    def list_resource_templates(self) -> list[dict[str, Any]]:
        """返回标准 MCP 动态资源 URI 模板列表。"""
        return list(MCP_RESOURCE_TEMPLATES)

    def list_prompts(self) -> list[dict[str, Any]]:
        """返回标准 MCP 投研提示词模板列表。"""
        return list(MCP_PROMPTS)

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """执行指定统一数据工具并返回结构化字典结果（外部 MCP 禁止直接触发策略提案写工具）。"""
        defn = self._registry.get_definition(name)
        if defn is None:
            raise ValueError(f"未知的 MCP 工具: {name}")
        if not defn.external or not defn.read_only:
            raise PermissionError(f"安全边界拦截：外部 MCP 不允许直接执行变更提案工具 [{name}]，请在本地终端操作")
        res = await self._registry.execute(name, arguments or {})
        if not res.ok:
            raise RuntimeError(res.error or f"工具 {name} 执行失败")
        return res.data or {}

    async def read_resource(self, uri: str) -> dict[str, Any]:
        """读取指定 `alphapulse://...` 资源并返回 MCP `resources/read` 负载。"""
        clean_uri = (uri or "").strip()
        if not any(r["uri"] == clean_uri for r in self.list_resources()):
            raise ValueError("未知或未授权资源")
        data = await self.call_tool(clean_uri.rsplit("/", 1)[1], {})
        return {"contents": [{"uri": clean_uri, "mimeType": "application/json",
                              "text": json.dumps(data, ensure_ascii=False, default=str)}]}

    def get_prompt(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        symbol = str((arguments or {}).get("symbol", "")).strip()
        if name != "deep_stock_analysis" or not symbol:
            raise ValueError("请选择有效模板并指定证券")
        return {"messages": [{"role": "user", "content": {"type": "text",
                "text": f"请使用可见工具核对 {symbol} 的行情和来源，仅按实际返回的指标分析，说明数据缺口。"}}]}

    async def handle_jsonrpc(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        """处理单个标准 JSON-RPC 2.0 请求帧（通知帧无 id 时返回 None）。"""
        has_id = "id" in payload
        req_id = payload.get("id")
        method = str(payload.get("method") or "")
        params = payload.get("params") or {}

        # MCP JSON-RPC 通知帧（如 notifications/initialized）无需返回响应体
        if method.startswith("notifications/"):
            if not has_id:
                return None
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        try:
            if method == "initialize":
                req_ver = str(params.get("protocolVersion") or MCP_PROTOCOL_VERSION)
                chosen_ver = (
                    req_ver if req_ver in SUPPORTED_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
                )
                result: Any = {
                    "protocolVersion": chosen_ver,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": "alphapulse-mcp",
                        "version": __version__,
                    },
                    "instructions": (
                        "AlphaPulse A股全维度投研数据 MCP Server。"
                        "遇到中文股票名称可先调用 search_securities 或直接传中文名给个股工具；"
                        "分析全市场/连板/消息/竞价/持仓时请优先调用对应实时工具并严禁编造数据。"
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                tool_name = str(params.get("name") or "")
                tool_args = params.get("arguments", {})
                if not isinstance(tool_args, dict):
                    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "arguments 必须是对象"}}
                defn = self._registry.get_definition(tool_name)
                if defn is None:
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32602, "message": f"未知的 MCP 工具: {tool_name}"},
                    }
                if not defn.external or not defn.read_only:
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {
                            "code": -32602,
                            "message": f"安全边界拦截：外部 MCP 不允许直接执行变更提案工具 [{tool_name}]，请在本地终端操作",
                        },
                    }
                exec_res = await self._registry.execute(
                    tool_name, tool_args
                )
                if exec_res.ok:
                    from app.api.sse_utils import safe_json_dumps, sanitize_json_value

                    tool_out = sanitize_json_value(exec_res.data or {})
                    result = {
                        "content": [
                            {
                                "type": "text",
                                "text": safe_json_dumps(tool_out),
                            }
                        ],
                        "structuredContent": tool_out,
                        "meta": {
                            "tool": exec_res.tool,
                            "label": exec_res.label,
                            "duration_ms": exec_res.duration_ms,
                            "summary": exec_res.summary,
                        },
                        "isError": False,
                    }
                else:
                    result = {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"error": exec_res.error, "tool": tool_name},
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "isError": True,
                    }
            elif method == "resources/list":
                result = {"resources": self.list_resources()}
            elif method == "resources/templates/list":
                result = {"resourceTemplates": self.list_resource_templates()}
            elif method == "resources/read":
                uri = str(params.get("uri") or "")
                result = await self.read_resource(uri)
            elif method == "prompts/list":
                result = {"prompts": self.list_prompts()}
            elif method == "prompts/get":
                p_name = str(params.get("name") or "")
                p_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                result = self.get_prompt(p_name, p_args)
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }

            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except ValueError as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": str(exc)},
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }

    async def handle_jsonrpc_payload(
        self, payload: dict[str, Any] | list[dict[str, Any]]
    ) -> dict[str, Any] | list[dict[str, Any]] | None:
        """处理单个对象或 JSON-RPC 2.0 批处理数组（批内并发执行并保持原顺序）。"""
        if isinstance(payload, list):
            if len(payload) > 12:
                return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "批量调用上限 12"}}
            dict_items = [item for item in payload if isinstance(item, dict)]
            if not dict_items:
                return None
            raw_res = await asyncio.gather(*(self.handle_jsonrpc(it) for it in dict_items))
            responses = [r for r in raw_res if r is not None]
            return responses if responses else None
        return await self.handle_jsonrpc(payload)
