import { describe, expect, it } from 'vitest';
import {
  AUTO_FRAMING_PREF_KEY,
  isAutoFramingEnabled,
  isHostAutoFramingCommand,
  setAutoFramingEnabled,
} from './auto-framing';

function memoryStorage(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
  };
}

describe('host auto-framing preference', () => {
  it('defaults to enabled when preference is absent', () => {
    expect(isAutoFramingEnabled(memoryStorage())).toBe(true);
  });

  it('persists an explicit opt-out and opt-in', () => {
    const storage = memoryStorage();
    setAutoFramingEnabled(false, storage);
    expect(storage.getItem(AUTO_FRAMING_PREF_KEY)).toBe('0');
    expect(isAutoFramingEnabled(storage)).toBe(false);
    setAutoFramingEnabled(true, storage);
    expect(isAutoFramingEnabled(storage)).toBe(true);
  });

  it('recognizes only host-marked zoom_to_bbox commands', () => {
    expect(isHostAutoFramingCommand('zoom_to_bbox', { auto_framing: true })).toBe(true);
    expect(isHostAutoFramingCommand('ZOOM_TO_BBOX', { auto_framing: true })).toBe(true);
    expect(isHostAutoFramingCommand('zoom_to_bbox', {})).toBe(false);
    expect(isHostAutoFramingCommand('fly_to', { auto_framing: true })).toBe(false);
  });

  it('fails open when browser storage is unavailable', () => {
    const storage = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); } };
    expect(isAutoFramingEnabled(storage)).toBe(true);
    expect(() => setAutoFramingEnabled(false, storage)).not.toThrow();
  });

  it('does not confuse a normal product command with auto framing', () => {
    expect(isHostAutoFramingCommand('apply_layer', { auto_framing: true })).toBe(false);
    expect(isHostAutoFramingCommand('zoom_to_bbox', { bbox: [1, 2, 3, 4] })).toBe(false);
  });

  it('survives malformed preference values by keeping default behavior', () => {
    expect(isAutoFramingEnabled(memoryStorage({ [AUTO_FRAMING_PREF_KEY]: 'false' }))).toBe(true);
  });
});
