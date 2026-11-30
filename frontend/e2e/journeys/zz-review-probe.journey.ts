/* Temporary review probe — DELETE AFTER RUN. Diagnoses j53 100k virtualization failure. */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { overrideRefRoutes, openAttributeTable, type DatasetSpec } from '../helpers/attribute-stubs';

test.use({ trace: 'off' });

test('probe: 100k scroll diagnostics', async ({ page }) => {
  const world = defaultWorld();
  (world.mapState.map_state as unknown as { mapspec: unknown }).mapspec = {
    version: '2', layers: [], sources: {}, view: { center: [104.06, 30.66], zoom: 11 },
  };
  (world.mapState.map_state as unknown as Record<string, unknown>)._cartographic_mutation_revision = 5;
  await bootstrapMock(page, world);
  const spec: DatasetSpec = { ref: 'ref:j1-hotspot', total: 100_000, revision: 3 };
  await overrideRefRoutes(page, spec);
  await page.goto('/');
  await awaitShellReady(page);
  await sendChat(page, '加载成都小学数据');
  await page.waitForTimeout(1200);
  await openAttributeTable(page);
  await expect(page.getByTestId('attribute-row-count')).toContainText('100,000', { timeout: 15_000 });
  await page.getByTestId('attribute-load-more').click();
  await expect(page.getByTestId('attribute-row-count')).toContainText('显示 400', { timeout: 15_000 });
  const grid = page.getByRole('grid');
  const before = await grid.evaluate((el) => {
    const pres = el.querySelector('[role="presentation"][style*="height"]') as HTMLElement | null;
    return {
      styleHeightFirst: pres?.getAttribute('style'),
      presRectH: pres?.getBoundingClientRect().height,
      wrapperH: pres?.parentElement?.getBoundingClientRect().height,
      rectH: el.getBoundingClientRect().height,
      scrollHeightReadSecond: el.scrollHeight,
      scrollTop: el.scrollTop, clientHeight: el.clientHeight,
      rows: document.querySelectorAll('[role="row"][tabindex]').length,
      first: document.querySelector('[role="row"][tabindex]')?.getAttribute('data-testid'),
      countText: document.querySelector('[data-testid="attribute-row-count"]')?.textContent,
      panelCount: document.querySelectorAll('[data-testid="attribute-table-panel"]').length,
    };
  });
  console.log('PROBE-BEFORE', JSON.stringify(before));
  await grid.evaluate((el) => { el.scrollTop = 250 * 28; });
  await page.waitForTimeout(1500);
  const after = await grid.evaluate((el) => ({
    scrollTop: el.scrollTop, scrollHeight: el.scrollHeight, clientHeight: el.clientHeight,
    rows: document.querySelectorAll('[role="row"][tabindex]').length,
    ids: Array.from(document.querySelectorAll('[role="row"][tabindex]')).slice(0, 3).map((r) => r.getAttribute('data-testid')),
    total: document.querySelector('[role="presentation"][style*="height"]')?.getAttribute('style'),
  }));
  console.log('PROBE-AFTER', JSON.stringify(after));
});
