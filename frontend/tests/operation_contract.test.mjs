import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const lib = new URL("../src/lib/", import.meta.url);
const dedicated = new URL("../../backend/scripts/dedicated_routes.txt", import.meta.url);

function pathOf(node) {
  if (ts.isStringLiteralLike(node)) return node.text.split("?")[0];
  if (!ts.isTemplateExpression(node)) return undefined;
  let path = node.head.text;
  for (const span of node.templateSpans) {
    if (path.includes("?")) break;
    // URL 尾部可选的查询串不属于路径参数。
    if (ts.isConditionalExpression(span.expression) && span.expression.whenTrue.text?.startsWith("?")) break;
    path += "{}" + span.literal.text;
  }
  return path.split("?")[0];
}

test("手写 HTTP 调用仅用于后端清单中已审核的专用入口", () => {
  const allowed = new Set(readFileSync(dedicated, "utf8").split(/\r?\n/)
    .map(line => line.trim().replace(/\{[^}]+\}/g, "{}"))
    .filter(line => line && !line.startsWith("#")));
  const calls = [];
  for (const file of readdirSync(lib).filter(name => /^api.*\.ts$/.test(name))) {
    const source = ts.createSourceFile(file, readFileSync(new URL(file, lib), "utf8"), ts.ScriptTarget.Latest);
    function visit(node) {
      if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === "requestJson") {
        const [pathNode, options] = node.arguments;
        const path = pathOf(pathNode);
        const method = options && ts.isObjectLiteralExpression(options)
          ? options.properties.find(p => ts.isPropertyAssignment(p) && p.name.text === "method")?.initializer
          : undefined;
        const route = (method ? method.text : "GET") + " " + path;
        const line = source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
        assert.ok(allowed.has(route), file + ":" + line + " 请使用生成的客户端或核对专用入口 " + route);
        calls.push(route);
      }
      ts.forEachChild(node, visit);
    }
    visit(source);
  }
  assert.ok(calls.length > 0, "未识别到待检查的 API 封装");
});
