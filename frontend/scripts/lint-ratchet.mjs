#!/usr/bin/env node
/**
 * ESLint ratchet gate.
 *
 * 目标：历史告警只减不增。
 *  - 新文件出现任何 error/warning → 失败；
 *  - 已有文件问题数高于基线 → 失败；
 *  - 问题数低于基线 / 文件已清零但基线未更新 → 失败，提示运行 --update，
 *    保证基线随着分批清理持续收紧（真正的棘轮）。
 *
 * 用法：
 *   npm run lint:ratchet          # CI / 本地校验
 *   npm run lint:ratchet:update   # 清理后收紧基线
 */

import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const baselinePath = resolve(frontendRoot, ".eslint-ratchet.json");
const eslintBin = resolve(frontendRoot, "node_modules/eslint/bin/eslint.js");
const update = process.argv.includes("--update");

function runEslint() {
  if (!existsSync(eslintBin)) {
    console.error("❌ 未找到 eslint，请先执行 npm ci");
    process.exit(1);
  }
  const result = spawnSync(process.execPath, [eslintBin, ".", "-f", "json"], {
    cwd: frontendRoot,
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  });
  if (result.error) {
    console.error("❌ 运行 eslint 失败:", result.error.message);
    process.exit(1);
  }
  if (!result.stdout) {
    console.error("❌ eslint 无 JSON 输出");
    console.error(result.stderr || "");
    process.exit(1);
  }
  try {
    return JSON.parse(result.stdout);
  } catch {
    console.error("❌ 无法解析 eslint JSON 输出");
    console.error(result.stdout.slice(0, 500));
    process.exit(1);
  }
}

function collect(results) {
  const files = {};
  for (const file of results) {
    if (!file.messages?.length) continue;
    const path = relative(frontendRoot, file.filePath).split(sep).join("/");
    const errors = file.messages.filter((m) => m.severity === 2).length;
    const warnings = file.messages.filter((m) => m.severity === 1).length;
    if (errors || warnings) files[path] = { errors, warnings };
  }
  return files;
}

function totals(files) {
  return Object.values(files).reduce(
    (acc, f) => ({ errors: acc.errors + f.errors, warnings: acc.warnings + f.warnings }),
    { errors: 0, warnings: 0 },
  );
}

const current = collect(runEslint());

if (update) {
  const payload = {
    version: 1,
    generatedAt: new Date().toISOString(),
    files: Object.fromEntries(Object.entries(current).sort(([a], [b]) => a.localeCompare(b))),
  };
  writeFileSync(baselinePath, `${JSON.stringify(payload, null, 2)}\n`);
  const t = totals(current);
  console.log(
    `✅ 已更新 ${relative(process.cwd(), baselinePath)}（${Object.keys(current).length} 文件，` +
      `${t.errors} errors / ${t.warnings} warnings）`,
  );
  process.exit(0);
}

if (!existsSync(baselinePath)) {
  console.error("❌ 找不到 .eslint-ratchet.json，请先运行 npm run lint:ratchet:update");
  process.exit(1);
}

const baseline = JSON.parse(readFileSync(baselinePath, "utf8")).files ?? {};
const failures = [];

for (const [file, { errors, warnings }] of Object.entries(current)) {
  const base = baseline[file];
  if (!base) {
    failures.push(`新增文件含告警: ${file}（${errors} errors / ${warnings} warnings）`);
  } else if (errors > base.errors || warnings > base.warnings) {
    failures.push(
      `告警增加: ${file}（基线 ${base.errors}/${base.warnings}，当前 ${errors}/${warnings}）`,
    );
  } else if (errors < base.errors || warnings < base.warnings) {
    failures.push(
      `指标已改善: ${file}（基线 ${base.errors}/${base.warnings}，当前 ${errors}/${warnings}）` +
        " → 请运行 npm run lint:ratchet:update 收紧基线",
    );
  }
}

for (const file of Object.keys(baseline)) {
  if (!current[file]) {
    failures.push(`文件已清零: ${file} → 请运行 npm run lint:ratchet:update 移除基线`);
  }
}

if (failures.length) {
  console.error(`❌ ESLint ratchet 未通过（${failures.length} 项）:\n`);
  for (const failure of failures) console.error(`  - ${failure}`);
  console.error("\n提示: 修复后执行 npm run lint:ratchet:update 更新基线。");
  process.exit(1);
}

const t = totals(current);
console.log(
  `✅ ESLint ratchet passed（${Object.keys(current).length} 个存量文件，` +
    `${t.errors} errors / ${t.warnings} warnings；新文件须为 0）`,
);
