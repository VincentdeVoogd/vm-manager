import { describe, expect, it } from 'vitest';
import { comboEvents, KEY_COMBOS, wsUrl } from './console';

describe('comboEvents', () => {
	it('drukt in volgorde en laat omgekeerd los', () => {
		const cad = KEY_COMBOS[0].combos[0];
		expect(cad.label).toBe('Ctrl+Alt+Del');
		const events = comboEvents(cad.keys).map((e) => `${e.down ? '+' : '-'}${e.key.code}`);
		expect(events).toEqual([
			'+ControlLeft',
			'+AltLeft',
			'+Delete',
			'-Delete',
			'-AltLeft',
			'-ControlLeft'
		]);
	});

	it('gebruikt de juiste X11-keysyms', () => {
		const f2 = KEY_COMBOS[1].combos[1].keys[2];
		expect(f2).toEqual({ keysym: 0xffbf, code: 'F2' });
		const winL = KEY_COMBOS[0].combos.find((c) => c.label === 'Win+L')!;
		expect(winL.keys[1]).toEqual({ keysym: 0x6c, code: 'KeyL' }); // 'l'
	});
});

describe('wsUrl', () => {
	it('kiest ws of wss volgens de pagina', () => {
		expect(wsUrl('/api/x?ticket=a', { protocol: 'http:', host: 'localhost:5173' })).toBe(
			'ws://localhost:5173/api/x?ticket=a'
		);
		expect(wsUrl('/p', { protocol: 'https:', host: 'h' })).toBe('wss://h/p');
	});
});
