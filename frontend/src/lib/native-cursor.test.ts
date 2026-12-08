// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { NativeCursor, useNativeCursor } from './native-cursor';

describe('useNativeCursor', () => {
	it('vervangt de nagetekende pijl van noVNC', () => {
		const old = { detach: vi.fn() };
		const canvas = document.createElement('canvas');
		const rfb = { _cursor: old, _canvas: canvas };
		expect(useNativeCursor(rfb)).toBe(true);
		expect(old.detach).toHaveBeenCalledOnce();
		expect(rfb._cursor).toBeInstanceOf(NativeCursor);
		expect(canvas.style.cursor).toBe('none'); // tot de VM een pijl stuurt
	});

	it('doet niets bij een onbekende noVNC-versie', () => {
		expect(useNativeCursor({})).toBe(false);
	});

	it('lege pijl → geen cursor', () => {
		const canvas = document.createElement('canvas');
		const c = new NativeCursor();
		c.attach(canvas);
		canvas.style.cursor = 'default';
		c.change([], 0, 0, 0, 0);
		expect(canvas.style.cursor).toBe('none');
	});
});
