// Hulpfuncties voor de VNC-console (zonder DOM, dus testbaar).

export type ScaleMode = 'fit' | 1 | 1.25 | 1.5;

export const SCALE_OPTIONS: { mode: ScaleMode; label: string }[] = [
	{ mode: 'fit', label: 'Passend' },
	{ mode: 1, label: '100%' },
	{ mode: 1.25, label: '125%' },
	{ mode: 1.5, label: '150%' }
];

/** X11-keysyms (zoals VNC ze verwacht) + de bijhorende KeyboardEvent.code. */
export interface Key {
	keysym: number;
	code: string;
}

const K = {
	ctrl: { keysym: 0xffe3, code: 'ControlLeft' },
	alt: { keysym: 0xffe9, code: 'AltLeft' },
	shift: { keysym: 0xffe1, code: 'ShiftLeft' },
	win: { keysym: 0xffeb, code: 'MetaLeft' }, // Super_L
	del: { keysym: 0xffff, code: 'Delete' },
	tab: { keysym: 0xff09, code: 'Tab' },
	esc: { keysym: 0xff1b, code: 'Escape' },
	print: { keysym: 0xff61, code: 'PrintScreen' },
	f: (n: number): Key => ({ keysym: 0xffbe + n - 1, code: `F${n}` }),
	letter: (c: string): Key => ({
		keysym: c.charCodeAt(0),
		code: `Key${c.toUpperCase()}`
	})
} satisfies Record<string, Key | ((...a: never[]) => Key)>;

export interface Combo {
	label: string;
	keys: Key[];
	hint?: string;
}

export const KEY_COMBOS: { group: string; combos: Combo[] }[] = [
	{
		group: 'Algemeen',
		combos: [
			{ label: 'Ctrl+Alt+Del', keys: [K.ctrl, K.alt, K.del] },
			{ label: 'Windows-toets', keys: [K.win] },
			{ label: 'Alt+Tab', keys: [K.alt, K.tab] },
			{
				label: 'Ctrl+Shift+Esc',
				keys: [K.ctrl, K.shift, K.esc],
				hint: 'Taakbeheer'
			},
			{ label: 'Win+L', keys: [K.win, K.letter('l')], hint: 'Vergrendelen' },
			{ label: 'Print Screen', keys: [K.print] }
		]
	},
	{
		group: 'Linux-terminals',
		combos: [1, 2, 3, 4, 5, 6, 7].map((n) => ({
			label: `Ctrl+Alt+F${n}`,
			keys: [K.ctrl, K.alt, K.f(n)],
			hint: n === 1 || n === 7 ? 'vaak de grafische sessie' : undefined
		}))
	}
];

/** Toetsen in volgorde indrukken en in omgekeerde volgorde loslaten. */
export function comboEvents(keys: Key[]): { key: Key; down: boolean }[] {
	return [
		...keys.map((key) => ({ key, down: true })),
		...[...keys].reverse().map((key) => ({ key, down: false }))
	];
}

/** Volledige WebSocket-URL voor een pad van de backend (zelfde host als de pagina). */
export function wsUrl(path: string, loc: Pick<Location, 'protocol' | 'host'>): string {
	const scheme = loc.protocol === 'https:' ? 'wss' : 'ws';
	return `${scheme}://${loc.host}${path}`;
}
