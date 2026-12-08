import { describe, expect, it } from 'vitest';
import { comboEvents, KEY_COMBOS, keysymFor, PHYSICAL_KEYSYMS, SCALE_OPTIONS, validScale, wsUrl } from './console';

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

describe('fysieke toetsen', () => {
	it('azerty "1" (Shift + toets 1) blijft toets 1, niet het teken "!"', () => {
		// noVNC zou keysym "1" sturen; VMware maakt daar met Shift "!" van
		expect(keysymFor('physical', 'Digit1', 0x31)).toBe(0x31);
		// azerty "&" (zelfde toets zonder Shift): noVNC stuurt "&", wij toets 1
		expect(keysymFor('physical', 'Digit1', 0x26)).toBe(0x31);
	});

	it('letters volgens plaats: azerty A zit op de plaats van Q', () => {
		expect(keysymFor('physical', 'KeyQ', 0x61)).toBe(0x71);
	});

	it('AltGr, de <>-toets en dode toetsen krijgen een bruikbare keysym', () => {
		expect(keysymFor('physical', 'AltRight', 0xfe03)).toBe(0xffea);
		expect(keysymFor('physical', 'IntlBackslash', 0x3c)).toBe(0x3c);
		expect(keysymFor('physical', 'BracketLeft', null)).toBe(0x5b);
	});

	it('numpad altijd als numpad, ook met NumLock uit', () => {
		expect(keysymFor('physical', 'Numpad1', 0xff9c)).toBe(0xffb1); // KP_End → KP_1
		expect(keysymFor('physical', 'NumpadEnter', 0xff0d)).toBe(0xff8d);
	});

	it('andere toetsen en de modus "tekens" blijven zoals noVNC ze stuurt', () => {
		expect(keysymFor('physical', 'Escape', 0xff1b)).toBe(0xff1b);
		expect(keysymFor('physical', 'ShiftLeft', 0xffe1)).toBe(0xffe1);
		expect(keysymFor('chars', 'Digit1', 0x26)).toBe(0x26);
	});

	it('elke keysym wijst naar één toets (geen dubbele)', () => {
		const values = Object.values(PHYSICAL_KEYSYMS);
		expect(new Set(values).size).toBe(values.length);
	});
});

describe('schaal', () => {
	it('alleen Passend, 100% en 150%; oude 125% wordt Passend', () => {
		expect(SCALE_OPTIONS.map((o) => o.label)).toEqual(['Passend', '100%', '150%']);
		expect(validScale(1.5)).toBe(1.5);
		expect(validScale(1.25)).toBe('fit');
		expect(validScale('rommel')).toBe('fit');
	});
});
