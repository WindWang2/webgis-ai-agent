/**
 * F319 回归：模型构建器节点参数框不得复用上一节点的脏 defaultValue。
 *
 * 场景：节点 A 与 B 有同名参数（distance）但值不同。用户在 A 改过参数后切到
 * B，B 的值框必须显示 B 自己的值；单纯聚焦再失焦不得把旧文本写进 B 的
 * params（也不得把数值转成字符串）。
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import { NodePropsPanel } from './node-props-panel';
import type { ModelDocument } from '@/lib/workflow/model-graph';

function doc(withA: unknown = 10, withB: unknown = 99): ModelDocument {
  return {
    schema_version: '1',
    name: 'm',
    description: '',
    source: { kind: 'manual', ref: '' },
    nodes: [
      {
        node_id: 'node_a',
        kind: 'transform',
        title: 'A',
        transform_op: 'buffer',
        params: { values: { distance: { value: withA } } },
      },
      {
        node_id: 'node_b',
        kind: 'transform',
        title: 'B',
        transform_op: 'buffer',
        params: { values: { distance: { value: withB } } },
      },
    ],
    edges: [],
    output_node_ids: [],
    layout: {},
  } as unknown as ModelDocument;
}

function panel(document: ModelDocument, selectedNodeId: string, onChangeParams = vi.fn()) {
  return (
    <NodePropsPanel
      document={document}
      selectedNodeId={selectedNodeId}
      capabilities={null}
      onChangeNode={vi.fn()}
      onChangeParams={onChangeParams}
      onChangeModelParams={vi.fn()}
      onDeleteNode={vi.fn()}
    />
  );
}

function renderPanel(document: ModelDocument, selectedNodeId: string) {
  const onChangeParams = vi.fn();
  const utils = render(panel(document, selectedNodeId, onChangeParams));
  return { onChangeParams, ...utils };
}

const valueInput = () => screen.getByLabelText('值') as HTMLInputElement;

describe('F319 · NodeParamsEditor 节点切换不复用脏 defaultValue', () => {
  it('切到同名参数的节点 B 时，值框显示 B 自己的值而非 A 的输入', () => {
    const { rerender } = renderPanel(doc(), 'node_a');
    // 在 A 里把 10 改成 42（DOM 值变脏）。
    fireEvent.change(valueInput(), { target: { value: '42' } });
    expect(valueInput().value).toBe('42');

    // 切到 B（父组件未传 key 时 DOM 输入框被复用）。
    rerender(panel(doc(), 'node_b'));
    expect(screen.getByLabelText('节点 ID')).toHaveValue('node_b');
    expect(valueInput().value).toBe('99');
  });

  it('单纯聚焦再失焦（文本未变）不写 params', () => {
    const { onChangeParams } = renderPanel(doc(), 'node_b');
    valueInput().focus();
    fireEvent.blur(valueInput());
    expect(onChangeParams).not.toHaveBeenCalled();
  });

  it('真实修改才提交，且数值保持数值类型（不转字符串）', () => {
    const { onChangeParams } = renderPanel(doc(), 'node_a');
    fireEvent.change(valueInput(), { target: { value: '12' } });
    fireEvent.blur(valueInput());
    expect(onChangeParams).toHaveBeenCalledTimes(1);
    expect(onChangeParams).toHaveBeenCalledWith('node_a', { distance: { value: 12 } });
  });

  it('对象值可 JSON 解析时写回结构化值；解析失败按文本交后端 validate 兜底', () => {
    const objDoc = doc({ units: 'km' }, { units: 'mi' });
    const first = renderPanel(objDoc, 'node_a');
    fireEvent.change(valueInput(), { target: { value: '{"units":"m"}' } });
    fireEvent.blur(valueInput());
    expect(first.onChangeParams).toHaveBeenCalledWith('node_a', {
      distance: { value: { units: 'm' } },
    });
    first.unmount();

    const second = renderPanel(objDoc, 'node_a');
    fireEvent.change(valueInput(), { target: { value: '{not json' } });
    fireEvent.blur(valueInput());
    expect(second.onChangeParams).toHaveBeenCalledWith('node_a', {
      distance: { value: '{not json' },
    });
  });

  it('外部改值（撤销/重做）后同一节点的值框跟随新值', () => {
    const { rerender } = renderPanel(doc(10, 99), 'node_a');
    // 提交 42：父组件以新 document 回灌（节点未切换）。
    fireEvent.change(valueInput(), { target: { value: '42' } });
    fireEvent.blur(valueInput());
    rerender(panel(doc(42, 99), 'node_a'));
    expect(valueInput().value).toBe('42');
    // 撤销：外部把 A 的值改回 10 —— 非受控框不得停留在 42。
    rerender(panel(doc(10, 99), 'node_a'));
    expect(valueInput().value).toBe('10');
  });
});
