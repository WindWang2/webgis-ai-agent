/**
 * Playwright 固定 sleep 棘轮（F-15 后续治理）。
 *
 * `page.waitForTimeout(...)` 只在三类场景允许保留：
 *   1. 动画/相机过渡本身是待测前提；
 *   2. 静息窗口本身就是测量断言；
 *   3. 外部服务没有就绪信号时的有界重试退避。
 *
 * 其余等待必须改用生产可见信号：Playwright expect/poll、waitForResponse、
 * DOM 状态、服务端投影或 Vitest fake timers。基线只减不增。
 */
import { describe, expect, it } from 'vitest';
import { readdir, readFile } from 'node:fs/promises';
import path from 'node:path';

const FRONTEND_ROOT = path.resolve(import.meta.dirname, '../..');
const E2E_ROOT = path.join(FRONTEND_ROOT, 'e2e');
const BUDGET_PATH = path.join(import.meta.dirname, 'no-fixed-sleep-budget.json');
const SLEEP_LINE = /\bwaitForTimeout\s*\(/;

interface FixedSleepBudget {
  maxOccurrences: number;
  maxFiles: number;
  files: Record<string, number>;
  lockedAt: { occurrences: number; files: number; ref: string; date: string; note?: string };
}

async function collectTsFiles(dir: string, out: string[]): Promise<void> {
  const entries = await readdir(dir, { withFileTypes: true });
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) await collectTsFiles(full, out);
    else if (entry.isFile() && /\.(ts|tsx)$/.test(entry.name)) out.push(full);
  }
}

async function countFixedSleeps(): Promise<Record<string, number>> {
  const files: string[] = [];
  await collectTsFiles(E2E_ROOT, files);
  const counts: Record<string, number> = {};
  for (const file of files) {
    const content = await readFile(file, 'utf8');
    const count = content.split('\n').filter((line) => SLEEP_LINE.test(line)).length;
    if (count > 0) {
      counts[path.relative(FRONTEND_ROOT, file).split(path.sep).join('/')] = count;
    }
  }
  return counts;
}

describe('Playwright 固定 sleep 预算棘轮', () => {
  it('waitForTimeout 总量与分布不得超过已豁免基线', async () => {
    const budget = JSON.parse(await readFile(BUDGET_PATH, 'utf8')) as FixedSleepBudget;
    const actual = await countFixedSleeps();
    const total = Object.values(actual).reduce((sum, count) => sum + count, 0);
    const fileCount = Object.keys(actual).length;

    const details = Object.entries(actual)
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([file, count]) => `  ${count}  ${file}`)
      .join('\n');
    const message = [
      `waitForTimeout 实测 ${total} 处 / ${fileCount} 文件；基线 ${budget.maxOccurrences} 处 / ${budget.maxFiles} 文件`,
      `基线说明：${budget.lockedAt.note ?? '只减不增'}`,
      '若清理了豁免实例，请同步下调 no-fixed-sleep-budget.json；新增前先寻找生产就绪信号。',
      '当前分布：',
      details,
    ].join('\n');

    expect(total, message).toBeLessThanOrEqual(budget.maxOccurrences);
    expect(fileCount, message).toBeLessThanOrEqual(budget.maxFiles);
    for (const [file, count] of Object.entries(actual)) {
      expect(
        count,
        `${file} 出现 ${count} 处 waitForTimeout；该文件豁免上限为 ${budget.files[file] ?? 0}。\n${message}`,
      ).toBeLessThanOrEqual(budget.files[file] ?? 0);
    }
  });
});
