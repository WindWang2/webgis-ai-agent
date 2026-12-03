/**
 * `no-explicit-any` 预算棘轮（frontend quality ratchet, P2 2026-12-03）。
 *
 * 规则：frontend/{app,components,lib,hooks} 下非测试 ts/tsx 中 `: any`
 * 标注行数 / 文件数 **只减不增**。any-budget.json 是当前上限（不是目标）——
 * 每次清理存量后必须同步**下调**基线，让棘轮真正咬合；新增 any 位置即红。
 *
 * 与 scripts/debt_ratchet.py 的 frontend_explicit_any 的关系：后者是全仓
 * Python 侧债棘轮（TS 词法扫描、含测试文件、总量口径），本测试是前端
 * vitest 内自包含的轻量门（行级正则、不含测试文件），让前端贡献者在
 * `pnpm run test:ci` / `pnpm exec vitest run test/quality` 就地看到违规，
 * 不必去跑仓库根的 Python 脚本。两道门口径不同、互不替代。
 *
 * 计数口径（与 rg ':\s*any\b' 一致）：
 *   - 目录：app/ components/ lib/ hooks/（hooks 若不存在则跳过）
 *   - 文件：*.ts / *.tsx；排除 *.test.*、*.spec.*、__mocks__/、*.d.ts、scripts/
 *   - 行：一行内多次命中只计 1（rg 行匹配语义）
 */
import { describe, expect, it } from 'vitest';
import { readdir, readFile } from 'node:fs/promises';
import path from 'node:path';

/** 基线文件与本测试同目录；frontend 根 = 本文件向上两级。 */
const FRONTEND_ROOT = path.resolve(import.meta.dirname, '../..');
const BUDGET_PATH = path.join(import.meta.dirname, 'any-budget.json');
const SCAN_DIRS = ['app', 'components', 'lib', 'hooks'] as const;
const EXCLUDED_SEGMENTS = ['__mocks__', 'scripts'];
const ANY_LINE = /:\s*any\b/;

interface AnyBudget {
  /** 全量 `: any` 行数上限（只减不增）。 */
  maxLines: number;
  /** 含 `: any` 的文件数上限（只减不增）。 */
  maxFiles: number;
  /** 基线锁定时的实测值与提交，供回溯。 */
  lockedAt: { lines: number; files: number; ref: string; date: string };
}

function isExcluded(relPath: string): boolean {
  const base = path.basename(relPath);
  if (base.endsWith('.d.ts')) return true;
  if (/\.test\.(ts|tsx)$/.test(base) || /\.spec\.(ts|tsx)$/.test(base)) return true;
  return relPath.split(path.sep).some((seg) => EXCLUDED_SEGMENTS.includes(seg));
}

async function collectTargetFiles(dir: string, out: string[]): Promise<void> {
  let entries;
  try {
    entries = await readdir(dir, { withFileTypes: true });
  } catch {
    return; // 目录不存在（如顶层 hooks/）——静默跳过
  }
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (EXCLUDED_SEGMENTS.includes(entry.name)) continue;
      await collectTargetFiles(full, out);
    } else if (entry.isFile() && /\.(ts|tsx)$/.test(entry.name)) {
      const rel = path.relative(FRONTEND_ROOT, full);
      if (!isExcluded(rel)) out.push(full);
    }
  }
}

async function countAnyLines(): Promise<{ files: Record<string, number>; totalLines: number }> {
  const targets: string[] = [];
  for (const dir of SCAN_DIRS) {
    await collectTargetFiles(path.join(FRONTEND_ROOT, dir), targets);
  }
  const files: Record<string, number> = {};
  let totalLines = 0;
  for (const file of targets) {
    const content = await readFile(file, 'utf8');
    let hits = 0;
    for (const line of content.split('\n')) {
      if (ANY_LINE.test(line)) hits += 1;
    }
    if (hits > 0) {
      files[path.relative(FRONTEND_ROOT, file).split(path.sep).join('/')] = hits;
      totalLines += hits;
    }
  }
  return { files, totalLines };
}

describe('no-explicit-any 预算棘轮', () => {
  it('实测 `: any` 行数/文件数不得超过 any-budget.json 基线（只减不增）', async () => {
    const budget = JSON.parse(await readFile(BUDGET_PATH, 'utf8')) as AnyBudget;
    const { files, totalLines } = await countAnyLines();
    const totalFiles = Object.keys(files).length;

    const top = Object.entries(files)
      .sort(([, a], [, b]) => b - a)
      .slice(0, 10)
      .map(([file, hits]) => `  ${String(hits).padStart(3)}  ${file}`)
      .join('\n');

    const message =
      [
        `: any 实测 ${totalLines} 行 / ${totalFiles} 文件，基线上限 ${budget.maxLines} 行 / ${budget.maxFiles} 文件`,
        `（基线锁定于 ${budget.lockedAt.ref} @ ${budget.lockedAt.date}：${budget.lockedAt.lines} 行 / ${budget.lockedAt.files} 文件）`,
        '清理存量后请同步下调 any-budget.json（只减不增）；新增 `: any` 即违规。',
        'Top 违规文件：',
        top,
      ].join('\n') + '\n';

    const overLines = totalLines - budget.maxLines;
    const overFiles = totalFiles - budget.maxFiles;
    expect(
      overLines,
      `any 行数超基线 +${overLines}。\n${message}`,
    ).toBeLessThanOrEqual(0);
    expect(
      overFiles,
      `any 文件数超基线 +${overFiles}。\n${message}`,
    ).toBeLessThanOrEqual(0);
  });
});
