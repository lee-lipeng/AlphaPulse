"""从装配完成的 OpenAPI 生成类型和客户端，CI 可用 --check 检查漂移。"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import app  # noqa: E402
from app.operations import discover  # noqa: E402


def ts(node, root):
    if "$ref" in node:
        return ts(root["$defs"][node["$ref"].rsplit("/", 1)[1]], root)
    if "anyOf" in node:
        return " | ".join(dict.fromkeys(ts(item, root) for item in node["anyOf"]))
    if "enum" in node:
        return " | ".join(json.dumps(x) for x in node["enum"])
    if node.get("type") == "array":
        return "Array<" + ts(node["items"], root) + ">"
    if node.get("type") == "object":
        if patterns := node.get("patternProperties"):
            values = dict.fromkeys(ts(value, root) for value in patterns.values())
            return "Record<string, " + " | ".join(values) + ">"
        if not node.get("properties"):
            return "Record<string, unknown>"
        fields = []
        for name, value in node["properties"].items():
            marker = "" if name in node.get("required", []) else "?"
            fields.append(json.dumps(name) + marker + ": " + ts(value, root))
        return "{ " + "; ".join(fields) + " }"
    return {
        "integer": "number",
        "boolean": "boolean",
        "number": "number",
        "string": "string",
        "null": "null",
    }.get(node.get("type"), "unknown")


def generate():
    specs = discover()
    lines = [
        "// 由 backend/scripts/generate_operations.py 生成。",
        'import { requestJson, queryPath, type RequestOptions } from "./apiClient";',
        'import { operationPaths as paths } from "./operationPaths.generated";',
        "",
        "// 页面可选取部分字段并细化开放字典，已声明的字段须兼容服务端类型。",
        "type ResponseShape<T> = T extends Array<infer Item> ? ResponseShape<Item>[]",
        "  : T extends object ? string extends keyof T ? object | null : { [K in keyof T]?: ResponseShape<T[K]> }",
        "  : T;",
        "",
        "export interface OperationResults {",
    ]
    methods = []
    seen = set()
    standalone = set()
    exceptions = Path(__file__).with_name("dedicated_routes.txt")
    reviewed = {
        line
        for line in exceptions.read_text(encoding="utf8").splitlines()
        if line and not line.startswith("#")
    }

    for path, verbs in app.openapi()["paths"].items():
        for method, meta in verbs.items():
            if "x-effect" not in meta:
                standalone.add(method.upper() + " " + path)
                continue
            key = meta["operationId"]
            if key in seen:
                raise ValueError(key)
            seen.add(key)
            spec = specs[key]
            inputs = spec.inputs.model_json_schema()
            output = spec.output.model_json_schema()
            route = f"paths.{key}"
            if "x-params" in meta:
                query_keys = json.dumps(meta["x-params"])
                has_body = json.dumps(meta["x-body"])
                call = f'...mutation({route}, "{method.upper()}", args, {query_keys}, {has_body}, opts)'
            elif method == "get":
                call = f"queryPath({route}, args), opts"
            else:
                call = f'{route}, {{ ...opts, method: "POST", body: JSON.stringify(args) }}'
            lines.append(f"  {key}: {ts(output, output)};")
            result = f'OperationResults["{key}"]'
            methods.append(
                f"  {key}: <View extends ResponseShape<{result}> = {result}>(args: {ts(inputs, inputs)}, opts?: RequestOptions) => requestJson<View>({call}),"
            )
    if standalone != reviewed:
        raise ValueError(
            f"请声明领域操作或审查专用入口。新增 {sorted(standalone - reviewed)}，已移除 {sorted(reviewed - standalone)}"
        )
    if seen != specs.keys():
        raise ValueError(f"操作和路由不一致 {seen ^ specs.keys()}")
    lines.extend(["}", "", "export const operations = {", *methods])
    lines.append("""};

function mutation(
  path: string, method: string, args: Record<string, unknown>,
  keys: string[], body: boolean, opts?: RequestOptions,
): [string, RequestInit & RequestOptions] {
  const payload = { ...args };
  const params: Record<string, unknown> = {};
  for (const key of keys) {
    params[key] = args[key];
    delete payload[key];
  }
  return [queryPath(path, params), { ...opts, method, body: body ? JSON.stringify(payload) : undefined }];
}
""")
    return "\n".join(lines)


def generate_paths():
    # 将路径单独输出，使请求缓存无需反向依赖业务客户端。
    paths = {
        meta["operationId"]: path
        for path, verbs in app.openapi()["paths"].items()
        for meta in verbs.values() if "x-effect" in meta
    }
    invalidates = {key for spec in discover().values() for key in spec.invalidates}
    lines = [
        "// 由 backend/scripts/generate_operations.py 生成。",
        "export const operationPaths = {",
        *(f'  {key}: "{path}",' for key, path in sorted(paths.items())),
        "} as const;",
        "",
        "export type InvalidationKey =",
        "  | " + "\n  | ".join(json.dumps(k) for k in sorted(invalidates)) + ";",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    for name, result in [("operations", generate()), ("operationPaths", generate_paths())]:
        target = ROOT / f"frontend/src/lib/{name}.generated.ts"
        if "--check" in sys.argv:
            if not target.is_file() or result != target.read_text(encoding="utf8"):
                sys.exit(f"操作契约已变化，请重新生成 {target.name}")
        else:
            target.write_text(result, encoding="utf8")
