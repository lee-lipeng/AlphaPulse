"""按本地 V1 目录核验隔离服务的只读接口、输出契约与页面引用。只输出统计，不保存业务响应。"""

import argparse
import asyncio
import json
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def read_routes(specs, paths):
    """目录和路由须同时标明只读。遇到遗漏、重复或效果不一致时不发送任何请求。"""
    routes = {}
    reads = {k: v for k, v in specs.items() if not v.preview and not v.job}
    for path, verbs in paths.items():
        for method, meta in verbs.items():
            effect = meta.get("x-effect")
            name = meta.get("operationId")
            if effect not in {"query", "compute"}:
                if name in reads:
                    raise ValueError(f"只读路由标记冲突 {name}")
                continue
            if not path.startswith("/api/v1/") or method not in {"get", "post"}:
                raise ValueError(f"只读路由异常 {name}")
            if name not in reads or name in routes or reads[name].compute != (effect == "compute"):
                raise ValueError(f"只读操作声明冲突 {name}")
            routes[name] = (reads[name], method.upper(), path)
    if reads.keys() != routes.keys():
        raise ValueError(f"只读路由缺失 {sorted(reads.keys() - routes.keys())}")
    return routes


def required(spec):
    return spec.inputs.model_json_schema().get("required", [])


def prepare(routes, cases):
    """共享值仅填充必填项，单个操作的参数优先。全部输入校验完成后才开始访问本机。"""
    if not isinstance(cases, dict):
        raise ValueError("验收参数必须是 JSON 对象")
    shared, overrides = cases.get("shared", {}), cases.get("operations", {})
    if not isinstance(shared, dict) or not isinstance(overrides, dict):
        raise ValueError("共享参数和操作参数必须是对象")
    if shared.keys() - {key for spec, _, _ in routes.values() for key in required(spec)}:
        raise ValueError("共享项只能指定目录中的必填参数")
    if cases.keys() - {"shared", "operations"} or overrides.keys() - routes.keys():
        raise ValueError("存在未知配置或非只读操作")
    prepared = {}
    invalid = []
    for name, (spec, method, path) in routes.items():
        try:
            raw = {k: shared[k] for k in required(spec) if k in shared}
            options = overrides.get(name, {})
            if not isinstance(options, dict):
                raise ValueError("单一操作的参数必须是对象")
            raw.update(options)
            args = spec.parse(raw)
            spec.check_budget(args)
            params = args.model_dump(mode="json", exclude_unset=True)
            for key in re.findall(r"{([^{}]+)}", path):
                value = str(params.pop(key))
                if not value or value in (".", "..") or "/" in value or "\\" in value:
                    raise ValueError("无效路径参数")
                path = path.replace("{" + key + "}", quote(value, safe=""))
            prepared[name] = (method, path, params)
        except (HTTPException, KeyError, TypeError, ValueError):  # 只报操作名，避免回显用户输入。
            invalid.append(name)
    if invalid:
        raise ValueError(f"请核对参数或计算预算 {sorted(invalid)}")
    return prepared


async def check(client, routes, requests):
    limit = asyncio.Semaphore(2)

    async def call(name):
        method, path, params = requests[name]
        kwargs = {"params": params} if method == "GET" else {"json": params}
        async with limit:
            try:
                response = await client.request(method, path, **kwargs)
                row = {
                    "status": response.status_code,
                    "bytes": len(response.content),
                    "reference": bool(response.headers.get("X-AP-Result")),
                }
                if response.status_code != 200:
                    return {**row, "error": "http"}
                routes[name][0].output.model_validate(response.json())
                if not row["reference"]:
                    row["error"] = "missing_reference"
                return row
            except (httpx.HTTPError, ValueError) as exc:
                return {"error": type(exc).__name__}

    names = sorted(requests)
    return dict(zip(names, await asyncio.gather(*(call(k) for k in names)), strict=True))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--template", action="store_true", help="只列出所需参数，不访问服务")
    mode.add_argument("--inputs", type=Path, help="验收参数 JSON，显式指定后才执行")
    parser.add_argument("--port", type=int, help="临时验收服务的本机端口")
    args = parser.parse_args()

    from app.main import app
    from app.operations import discover

    routes = read_routes(discover(), app.openapi()["paths"])
    if args.template:
        fields = {k: None for spec, _, _ in routes.values() for k in required(spec)}
        print(json.dumps({"shared": fields, "operations": {}}, sort_keys=True, indent=2))
        return 0
    if not args.port or not 1 <= args.port <= 65535:
        parser.error("执行时须提供有效的本机端口")
    cases = json.loads(args.inputs.read_text(encoding="utf-8-sig"))
    requests = prepare(routes, cases)
    origin = f"http://127.0.0.1:{args.port}"
    headers = {"Origin": origin, "X-AP-Session": secrets.token_hex(24)}
    for header, setting in (("X-API-Key", "ALPHAPULSE_EXTERNAL_API_KEY"), ("X-AP-UI-Key", "ALPHAPULSE_UI_KEY")):
        if value := os.getenv(setting):
            headers[header] = value
    async with httpx.AsyncClient(base_url=origin, headers=headers, trust_env=False, timeout=120) as client:
        results = await check(client, routes, requests)
    failed = [k for k, row in results.items() if "error" in row]
    print(json.dumps(results, sort_keys=True, indent=2))
    print(f"只读操作通过 {len(results) - len(failed)}/{len(results)}，失败 {failed}", file=sys.stderr)
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
