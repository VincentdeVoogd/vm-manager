// Hulpfuncties voor de VNC-console (zonder DOM, dus testbaar).

export type ScaleMode = 'fit' | 1 | 1.5;

export const SCALE_OPTIONS: { mode: ScaleMode; label: string }[] = [
	{ mode: 'fit', label: 'Passend' },
	{ mode: 1, label: '100%' },
	{ mode: 1.5, label: '150%' }
];

/** Opgeslagen schaal lezen; oude of onbekende waarden (bv. 125% van vroeger) worden 'Passend'. */
export function validScale(value: unknown): ScaleMode {
	return SCALE_OPTIONS.some((o) => o.mode === value) ? (value as ScaleMode) : 'fit';
}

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

// ---- toetsenbord: "fysieke toetsen" ----
//
// noVNC stuurt standaard het *teken* dat je toetsenbord maakt (keysym). De VNC-server van
// VMware zet dat met een us-tabel terug om naar een toets, en geeft Shift/AltGr los mee. Op
// azerty gaat dat mis: "1" typ je met Shift, dus de VM krijgt Shift + 1 = "!". AltGr
// (ISO_Level3_Shift) en dode toetsen (^ ¨) staan niet eens in die tabel.
//
// In de modus "fysieke toetsen" sturen we per toets*plaats* (KeyboardEvent.code) de keysym die
// in VMware's us-tabel bij precies die toets hoort. De VM krijgt dan dezelfde toetsen als met
// een echt toetsenbord, en zijn eigen indeling bepaalt het teken. Toetsen die hier niet staan
// (Esc, F1, pijlen, Shift, Ctrl, ...) zijn niet afhankelijk van de indeling: die laten we zo.

export type KeyboardMode = 'physical' | 'chars';

export const KEYBOARD_MODES: { mode: KeyboardMode; label: string; title: string }[] = [
	{
		mode: 'physical',
		label: 'Fysiek',
		title: 'Toetsen volgens hun plaats; de toetsenbordindeling van de VM kiest het teken'
	},
	{
		mode: 'chars',
		label: 'Tekens',
		title: 'Het teken dat je toetsenbord maakt (standaard van noVNC; fout bij azerty)'
	}
];

const ascii = (c: string) => c.charCodeAt(0);

export const PHYSICAL_KEYSYMS: Readonly<Record<string, number>> = Object.freeze({
	// letters en cijfers (kleine letters: Shift gaat apart mee)
	...Object.fromEntries(
		[...'ABCDEFGHIJKLMNOPQRSTUVWXYZ'].map((c) => [`Key${c}`, ascii(c.toLowerCase())])
	),
	...Object.fromEntries([...'0123456789'].map((c) => [`Digit${c}`, ascii(c)])),
	Backquote: ascii('`'), // 0x029: ² op azerty
	Minus: ascii('-'),
	Equal: ascii('='),
	BracketLeft: ascii('['), // ^ ¨ op azerty (dode toets)
	BracketRight: ascii(']'),
	Backslash: 0x5c, // backslash, toets 0x02b: µ op azerty
	Semicolon: ascii(';'),
	Quote: ascii("'"),
	Comma: ascii(','),
	Period: ascii('.'),
	Slash: ascii('/'),
	// Extra toets naast linker-Shift (ISO, < > op azerty). Staat niet in VMware's us-tabel;
	// de backend zet een eigen tabel in de .vmx waarin "less" naar deze toets wijst.
	IntlBackslash: ascii('<'),
	Space: ascii(' '),
	// AltGr: Alt_R staat wel in de tabel, ISO_Level3_Shift (wat noVNC stuurt) niet.
	AltRight: 0xffea,
	// Numpad: altijd de numpad-toets; NumLock in de VM bepaalt cijfer of pijl.
	...Object.fromEntries([...'0123456789'].map((c) => [`Numpad${c}`, 0xffb0 + Number(c)])),
	NumpadDecimal: 0xffae,
	NumpadAdd: 0xffab,
	NumpadSubtract: 0xffad,
	NumpadMultiply: 0xffaa,
	NumpadDivide: 0xffaf,
	NumpadEnter: 0xff8d
});

/** Keysym om te sturen voor een toets. In de modus 'chars' blijft die van noVNC. */
export function keysymFor(
	mode: KeyboardMode,
	code: string,
	noVncKeysym: number | null
): number | null {
	if (mode === 'chars') return noVncKeysym;
	return PHYSICAL_KEYSYMS[code] ?? noVncKeysym;
}
