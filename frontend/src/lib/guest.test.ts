import { describe, expect, it } from 'vitest';
import { actionsFor, GUEST_ACTIONS, guestFamily, typeEvents, untypable } from './guest';

/** Leesbare weergave: "Shift+KeyA" per aanslag (alleen de 'down' van de gewone toets). */
function strokes(text: string, layout: 'us' | 'be'): string[] {
	const out: string[] = [];
	const held: string[] = [];
	for (const { key, down } of typeEvents(text, layout)) {
		const mod = key.code === 'ShiftLeft' ? 'Shift' : key.code === 'AltRight' ? 'AltGr' : null;
		if (mod) {
			if (down) held.push(mod);
			else held.splice(held.indexOf(mod), 1);
		} else if (down) out.push([...held, key.code].join('+'));
	}
	return out;
}

describe('typen in de gast', () => {
	it('US: tekens op hun eigen plek, Shift waar nodig', () => {
		expect(strokes('aQ1!:', 'us')).toEqual([
			'KeyA',
			'Shift+KeyQ',
			'Digit1',
			'Shift+Digit1',
			'Shift+Semicolon'
		]);
	});

	it('BE: AZERTY-plekken, cijfers met Shift, @ met AltGr', () => {
		expect(strokes('azqwm', 'be')).toEqual(['KeyQ', 'KeyW', 'KeyA', 'KeyZ', 'Semicolon']);
		expect(strokes('1-.@/', 'be')).toEqual([
			'Shift+Digit1',
			'Equal',
			'Shift+Comma',
			'AltGr+Digit2',
			'Shift+Period'
		]);
	});

	it('stuurt de US-keysym van de fysieke toets, en laat modifiers in omgekeerde volgorde los', () => {
		const events = typeEvents('A', 'be'); // BE: A ligt op de plek van US "q"
		expect(events.map((e) => [e.key.keysym, e.down])).toEqual([
			[0xffe1, true],
			['q'.charCodeAt(0), true],
			['q'.charCodeAt(0), false],
			[0xffe1, false]
		]);
	});

	it('weigert tekens die niet bestaan in de indeling', () => {
		expect(untypable('aé', 'us')).toEqual(['é']);
		expect(() => typeEvents('é', 'us')).toThrow('é');
		expect(untypable('é', 'be')).toEqual([]);
	});

	it('elk commando is te typen in beide indelingen', () => {
		for (const action of GUEST_ACTIONS.filter((a) => a.command)) {
			expect(untypable(action.command!, 'us'), action.id).toEqual([]);
			expect(untypable(action.command!, 'be'), action.id).toEqual([]);
		}
	});
});

describe('besturingssysteem van de gast', () => {
	it('herkent de familie uit het guestOS van VMware', () => {
		expect(guestFamily('debian12-64')).toBe('linux');
		expect(guestFamily('otherlinux-64')).toBe('linux');
		expect(guestFamily('freeBSD12-64')).toBe('freebsd');
		expect(guestFamily('windows11-64')).toBe('windows');
		expect(guestFamily('winNetEnterprise')).toBe('windows');
		expect(guestFamily(null)).toBe('other');
	});

	it('toont eerst de acties van het eigen besturingssysteem', () => {
		const ids = actionsFor('freebsd').map((a) => a.id);
		expect(ids.slice(0, 2)).toEqual(['freebsd-keyboard', 'freebsd-tools']);
		expect(ids).toHaveLength(GUEST_ACTIONS.length);
	});
});
