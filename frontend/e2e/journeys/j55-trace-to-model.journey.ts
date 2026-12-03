/** Journey 55 — successful trace → Model Builder → validation → publish (mock API). */
import { test, expect } from '@playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { analysisTurn } from '../fixtures/sse';
import { MODE } from '../helpers/mode';

const document = {
  schema_version: '1',
  name: '学校三档缓冲',
  description: '从成功轨迹提炼的缓冲模型',
  source: { kind: 'successful_trace', ref: 'a'.repeat(64) },
  params: [
    { name: 'buffer_distance', kind: 'number', label: '距离', required: true,
      minimum: 1, maximum: 10000, unit: 'm' },
    { name: 'buffer_unit', kind: 'enum', label: '单位', required: true,
      choices: ['m', 'km'] },
  ],
  nodes: [
    { node_id: 'data_subject', kind: 'data_input', role: 'subject', title: '学校点' },
    { node_id: 'buffer_analysis', kind: 'transform', transform_op: 'buffer',
      title: '缓冲', params: { values: {
        distance: { value: '$param:buffer_distance' }, unit: { value: '$param:buffer_unit' },
      } } },
    { node_id: 'output_buffer', kind: 'output', title: '缓冲输出' },
  ],
  edges: [
    { from_node: 'data_subject', from_port: 'subject', to_node: 'buffer_analysis', to_port: '' },
    { from_node: 'buffer_analysis', from_port: 'out', to_node: 'output_buffer', to_port: '' },
  ],
  output_node_ids: ['output_buffer'],
  layout: { data_subject: { x: 40, y: 40 }, buffer_analysis: { x: 240, y: 40 }, output_buffer: { x: 440, y: 40 } },
  evidence: {
    trace_digest: 'a'.repeat(64), model_fingerprint: 'fp-source',
    registry_digest: 'registry-v1', validation_level: 'not_evaluated',
    validation_receipt: '', reusable_scope: 'full_task',
  },
};

const draft = {
  id: 'draft-1', project_id: 'p-j', model_slug: 'school_buffer', name: document.name,
  description: document.description, document, revision_no: 1,
  document_fingerprint: 'fp-source', source_kind: 'successful_trace',
  source_ref: 'a'.repeat(64), template_id: '', latest_published_package_id: '',
  latest_published_version: '', created_by: 'u-e2e', created_at: '', updated_at: '',
};

test.describe('journey-55 成功轨迹到模型 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');

  test('preview → explicit save → dynamic validation → publish', async ({ page }) => {
    const world = defaultWorld();
    world.pushChat(analysisTurn({ sessionId: 's-j1', taskId: 't-j1' }));
    await bootstrapMock(page, world);

    let currentDraft = structuredClone(draft);
    const requests: Array<{ path: string; body: Record<string, unknown> }> = [];
    await page.route('**/api/v1/model-authoring/capabilities', (route) => route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ success: true, transform_ops: ['buffer'], data_roles: ['subject'], capabilities: [] }),
    }));
    await page.route('**/api/v1/model-authoring/projects/*/models', (route) => route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ success: true, models: [currentDraft] }),
    }));
    await page.route('**/api/v1/model-authoring/projects/*/models/school_buffer', (route) => route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ success: true, draft: currentDraft }),
    }));
    await page.route('**/api/v1/model-authoring/projects/*/trace-promotions/preview', (route) => route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ success: true, preview: {
        eligible: true, document, findings: [], trace_digest: 'a'.repeat(64),
        evidence: document.evidence, idempotency_key: 'tp_x', reusable_scope: 'full_task',
        omitted_call_ids: [], skill_association: { supported: false, reason: 'linear only' },
      } }),
    }));
    await page.route('**/api/v1/model-authoring/projects/*/trace-promotions/drafts', async (route) => {
      requests.push({ path: new URL(route.request().url()).pathname, body: route.request().postDataJSON() });
      await route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, draft: currentDraft, preview: {}, idempotent_reuse: false }) });
    });
    await page.route('**/api/v1/model-authoring/projects/*/models/school_buffer/validate', (route) => route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ success: true, valid: true, findings: [], document_fingerprint: currentDraft.document_fingerprint }),
    }));
    await page.route('**/api/v1/model-authoring/projects/*/models/school_buffer/validate-execution', async (route) => {
      requests.push({ path: new URL(route.request().url()).pathname, body: route.request().postDataJSON() });
      currentDraft = structuredClone(currentDraft);
      currentDraft.document.evidence.validation_level = 'original_replay';
      currentDraft.document.evidence.validation_receipt = 'r'.repeat(64);
      currentDraft.revision_no = 2;
      await route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, result: {
          ok: true, level: 'original_replay', validation_receipt: 'r'.repeat(64),
          package_id: 'umodel_validation_x', package_fingerprint: 'fp', instance_id: 'wi-1',
          run: { status: 'succeeded' }, bindings: {}, nodes: [],
        } }) });
    });
    await page.route('**/api/v1/model-authoring/projects/*/models/school_buffer/publish', async (route) => {
      requests.push({ path: new URL(route.request().url()).pathname, body: route.request().postDataJSON() });
      await route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, package_id: 'umodel_school_buffer', version: '1.0.0',
          fingerprint: 'fp-published', findings: [], pointer_stale: false, next_draft_revision: 3 }) });
    });

    await page.goto('/');
    await awaitShellReady(page);
    const exploreMode = page.locator('[data-testid="mode-explore"]');
    if (await exploreMode.count()) await exploreMode.first().click();
    await page.locator('#rail-tab-project').click();
    const projectSelect = page.getByRole('combobox', { name: '当前项目' });
    await expect(projectSelect).toBeVisible();
    await projectSelect.selectOption('p-j');
    await page.locator('#rail-tab-chat').click();
    await sendChat(page, '生成学校三档缓冲');
    await page.waitForTimeout(500);
    const analyzeMode = page.locator('[data-testid="mode-analyze"]');
    if (await analyzeMode.count()) await analyzeMode.first().click();
    await page.locator('#rail-tab-model').click();

    await page.getByTestId('trace-promotion-panel').getByRole('button', { name: '从成功任务提炼模型' }).click();
    await page.getByTestId('trace-turn-id').fill('turn-buffer');
    await page.getByTestId('trace-preview-btn').click();
    await expect(page.getByTestId('trace-preview-result')).toContainText('候选可保存为模型草稿');
    await expect(page.getByTestId('trace-save-draft-btn')).toBeDisabled();
    await page.getByRole('checkbox').check();
    await page.getByTestId('trace-save-draft-btn').click();
    await expect(page.getByTestId('canvas-node-data_subject')).toBeVisible();

    await page.getByTestId('validate-execution-btn').click();
    await expect(page.getByTestId('draft-validation-panel')).toContainText('成功');
    await page.getByTestId('validate-btn').click();
    await expect(page.getByTestId('publish-btn')).toBeEnabled();
    await page.getByTestId('publish-btn').click();
    await expect(page.getByTestId('publish-result')).toContainText('1.0.0');

    expect(requests.some((r) => r.path.endsWith('/trace-promotions/drafts') && r.body.confirm_reuse === true)).toBe(true);
    expect(requests.some((r) => r.path.endsWith('/validate-execution'))).toBe(true);
    expect(requests.some((r) => r.path.endsWith('/publish'))).toBe(true);
  });
});
