/**
 * R4 评审 F162 回归：依赖图必须如实披露「静态变量引用不会在另存后的工作流
 * 步骤间传递」，不再只画「绑定：x」与依赖边而无任何告警。
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { defaultTranslator } from '@/lib/i18n/translator';
import { DependencyGraphView } from './dependency-graph';
import type { PythonFlowGraphPreview } from '@/lib/api/python-exec';

const T = (key: string) => defaultTranslator(`pythonWorkbench.${key}`);

const BASE: PythonFlowGraphPreview = {
  nodes: [
    { step_id: 'step_1', label: 'step 1', bound_variables: [], dependencies: [] },
    { step_id: 'step_2', label: 'step 2', bound_variables: ['df'], dependencies: ['step_1'] },
  ],
  edges: [{ from_step: 'step_1', to_step: 'step_2', variables: ['df'] }],
  warnings: [],
};

describe('依赖图跨格变量披露（F162）', () => {
  it('节点标注为「引用变量」而非暗示运行期绑定', () => {
    render(<DependencyGraphView graph={BASE} />);
    expect(screen.getByText(defaultTranslator('pythonWorkbench.graph.binds', { vars: 'df' }))).toBeInTheDocument();
    expect(screen.queryByTestId('pyexec-depgraph-warnings')).toBeNull();
  });

  it('后端给出 blocking warning → 图上显示告警内容与原因', () => {
    const graph: PythonFlowGraphPreview = {
      ...BASE,
      warnings: [{
        code: 'WORKFLOW_CROSS_CELL_VARIABLES',
        severity: 'blocking',
        step_id: 'step_2',
        variables: 'df',
        message: '跨单元格变量不会在另存后的工作流步骤间传递；step_2 引用了 df。',
      }],
    };
    render(<DependencyGraphView graph={graph} />);
    const box = screen.getByTestId('pyexec-depgraph-warnings');
    expect(box).toHaveTextContent(T('graph.warningsTitle'));
    expect(box).toHaveTextContent('跨单元格变量不会在另存后的工作流步骤间传递');
  });
});
