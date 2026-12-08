// "Gast instellen": commando's in de VM laten typen via de console (werkt zonder VMware Tools).
//
// Hoe het typen werkt: VMware zet elke keysym om naar de scancode van een Amerikaans
// toetsenbord (toetsentabel "us", of onze kopie daarvan). Om een teken in de gast te krijgen,
// drukken we dus de *fysieke toets* in waarop dat teken ligt in de indeling van de gast:
// - de toets sturen we als de US-keysym van die plek (bv. de plek van US "q");
// - Shift en AltGr sturen we apart, zoals bij echt typen.
// Daarom moeten we weten welke indeling de gast nu gebruikt (US of Belgisch).

import type { Key } from './console';

export type GuestLayout = 'us' | 'be';
export type GuestFamily = 'linux' | 'freebsd' | 'windows' | 'other';

export const GUEST_LAYOUTS: { layout: GuestLayout; label: string; title: string }[] = [
	{ layout: 'us', label: 'US', title: 'De gast gebruikt een Amerikaans toetsenbord (standaard bij installatie)' },
	{ layout: 'be', label: 'BE', title: 'De gast gebruikt al een Belgisch (AZERTY) toetsenbord' }
];

const SHIFT: Key = { keysym: 0xffe1, code: 'ShiftLeft' };
const ALTGR: Key = { keysym: 0xffea, code: 'AltRight' }; // zoals in de fysieke modus

// Elke fysieke toets: KeyboardEvent.code -> US-keysym van die plek.
const KEY_ROWS: [string, string][] = [
	['Backquote', '`'],
	['Digit1', '1'],
	['Digit2', '2'],
	['Digit3', '3'],
	['Digit4', '4'],
	['Digit5', '5'],
	['Digit6', '6'],
	['Digit7', '7'],
	['Digit8', '8'],
	['Digit9', '9'],
	['Digit0', '0'],
	['Minus', '-'],
	['Equal', '='],
	['BracketLeft', '['],
	['BracketRight', ']'],
	['Backslash', '\\'],
	['Semicolon', ';'],
	['Quote', "'"],
	['Comma', ','],
	['Period', '.'],
	['Slash', '/'],
	['Space', ' '],
	...'abcdefghijklmnopqrstuvwxyz'.split('').map((c): [string, string] => [`Key${c.toUpperCase()}`, c])
];
const US_KEYSYM: Record<string, number> = Object.fromEntries(
	KEY_ROWS.map(([code, ch]) => [code, ch.charCodeAt(0)])
);
// ISO-toets (< > op AZERTY): werkt alleen met de eigen toetsentabel van VM Manager.
US_KEYSYM.IntlBackslash = 0x3c;

interface Stroke {
	code: string;
	shift?: boolean;
	altgr?: boolean;
}

/** Per toets: [gewoon, met Shift, met AltGr] (leeg = geen of een dode toets). */
type LayoutRows = Record<string, [string, string, string?]>;

function letters(swap: Record<string, string> = {}): LayoutRows {
	const rows: LayoutRows = {};
	for (const c of 'abcdefghijklmnopqrstuvwxyz') {
		const ch = swap[c] ?? c;
		rows[`Key${c.toUpperCase()}`] = [ch, ch.toUpperCase()];
	}
	return rows;
}

const US_ROWS: LayoutRows = {
	...letters(),
	Backquote: ['`', '~'],
	Digit1: ['1', '!'],
	Digit2: ['2', '@'],
	Digit3: ['3', '#'],
	Digit4: ['4', '$'],
	Digit5: ['5', '%'],
	Digit6: ['6', '^'],
	Digit7: ['7', '&'],
	Digit8: ['8', '*'],
	Digit9: ['9', '('],
	Digit0: ['0', ')'],
	Minus: ['-', '_'],
	Equal: ['=', '+'],
	BracketLeft: ['[', '{'],
	BracketRight: [']', '}'],
	Backslash: ['\\', '|'],
	Semicolon: [';', ':'],
	Quote: ["'", '"'],
	Comma: [',', '<'],
	Period: ['.', '>'],
	Slash: ['/', '?'],
	Space: [' ', ' ']
};

// Belgisch AZERTY (Windows "Belgian (Period)" / Linux "be"). Dode toetsen (^ ¨ ´ ` ~) laten we weg.
const BE_ROWS: LayoutRows = {
	...letters({ q: 'a', a: 'q', w: 'z', z: 'w' }),
	KeyM: [',', '?'],
	Semicolon: ['m', 'M'],
	Backquote: ['²', '³'],
	Digit1: ['&', '1', '|'],
	Digit2: ['é', '2', '@'],
	Digit3: ['"', '3', '#'],
	Digit4: ["'", '4'],
	Digit5: ['(', '5'],
	Digit6: ['§', '6'],
	Digit7: ['è', '7'],
	Digit8: ['!', '8'],
	Digit9: ['ç', '9', '{'],
	Digit0: ['à', '0', '}'],
	Minus: [')', '°'],
	Equal: ['-', '_'],
	BracketLeft: ['', '', '['],
	BracketRight: ['$', '*', ']'],
	Quote: ['ù', '%'],
	Backslash: ['µ', '£'],
	IntlBackslash: ['<', '>', '\\'],
	Comma: [';', '.'],
	Period: [':', '/'],
	Slash: ['=', '+'],
	Space: [' ', ' ']
};

function charMap(rows: LayoutRows): Map<string, Stroke> {
	const map = new Map<string, Stroke>();
	for (const [code, [plain, shifted, altgr]] of Object.entries(rows)) {
		// Eerst de eenvoudigste aanslag: gewoon > Shift > AltGr.
		if (altgr && !map.has(altgr)) map.set(altgr, { code, altgr: true });
		if (shifted && !map.has(shifted)) map.set(shifted, { code, shift: true });
		if (plain) map.set(plain, { code });
	}
	return map;
}

const CHAR_MAPS: Record<GuestLayout, Map<string, Stroke>> = {
	us: charMap(US_ROWS),
	be: charMap(BE_ROWS)
};

/** Tekens die niet te typen zijn in deze indeling (leeg = alles kan). */
export function untypable(text: string, layout: GuestLayout): string[] {
	return [...new Set([...text].filter((c) => !CHAR_MAPS[layout].has(c)))];
}

export type KeyEvent = { key: Key; down: boolean };

function pushChar(events: KeyEvent[], ch: string, layout: GuestLayout): void {
	const stroke = CHAR_MAPS[layout].get(ch)!;
	const key: Key = { keysym: US_KEYSYM[stroke.code], code: stroke.code };
	const mods = [stroke.shift && SHIFT, stroke.altgr && ALTGR].filter(Boolean) as Key[];
	for (const m of mods) events.push({ key: m, down: true });
	events.push({ key, down: true }, { key, down: false });
	for (const m of [...mods].reverse()) events.push({ key: m, down: false });
}

/** Toetsaanslagen (indrukken/loslaten) om `text` te typen in een gast met deze indeling. */
export function typeEvents(text: string, layout: GuestLayout): KeyEvent[] {
	const missing = untypable(text, layout);
	if (missing.length) throw new Error(`Niet te typen in deze indeling: ${missing.join(' ')}`);
	const events: KeyEvent[] = [];
	for (const ch of text) pushChar(events, ch, layout);
	return events;
}

// ---- plakken (zonder VMware Tools) ----
// Zonder Tools kent VMware het klembord van de gast niet. Plakken doen we daarom door de
// tekst als toetsaanslagen te typen, net als bij "Gast instellen".

const ENTER: Key = { keysym: 0xff0d, code: 'Enter' };
const TAB: Key = { keysym: 0xff09, code: 'Tab' };

/** Langer typen duurt te lang (± 15 ms per teken) en is meestal een vergissing. */
export const MAX_PASTE = 5000;

/** Tekens uit tekstverwerkers en websites die op een toetsenbord niet bestaan. */
const LOOKALIKES: Record<string, string> = {
	' ': ' ', // harde spatie
	'‘': "'",
	'’': "'",
	'“': '"',
	'”': '"',
	'–': '-',
	'—': '-',
	'…': '...'
};

/** Windows-regeleinden → \n, "slimme" aanhalingstekens → gewone. */
export function normalizePaste(text: string): string {
	return text
		.replace(/\r\n?/g, '\n')
		.replace(/[ ‘’“”–—…]/g, (c) => LOOKALIKES[c]);
}

export interface PastePlan {
	events: KeyEvent[];
	/** Tekens die in deze indeling niet te typen zijn: die slaan we over. */
	skipped: string[];
	/** Aantal tekens dat getypt wordt (Enter en Tab tellen mee, Shift/AltGr niet). */
	chars: number;
	/** Aantal Enters: in een terminal voert elke Enter een regel uit. */
	enters: number;
}

/** Tekst plakken als toetsaanslagen; Enter en Tab als echte toetsen. */
export function pasteEvents(text: string, layout: GuestLayout): PastePlan {
	const events: KeyEvent[] = [];
	const skipped = new Set<string>();
	let enters = 0;
	let chars = 0;
	for (const ch of normalizePaste(text)) {
		const special = ch === '\n' ? ENTER : ch === '\t' ? TAB : null;
		if (special) {
			events.push({ key: special, down: true }, { key: special, down: false });
			if (special === ENTER) enters++;
		} else if (CHAR_MAPS[layout].has(ch)) {
			pushChar(events, ch, layout);
		} else {
			skipped.add(ch);
			continue;
		}
		chars++;
	}
	return { events, skipped: [...skipped], chars, enters };
}

/** Familie van het besturingssysteem, uit het guestOS van VMware (bv. "debian12-64"). */
export function guestFamily(guestOs: string | null): GuestFamily {
	const os = (guestOs ?? '').toLowerCase();
	if (os.includes('windows') || /^win/.test(os)) return 'windows';
	if (os.includes('freebsd')) return 'freebsd';
	if (/linux|debian|ubuntu|kali|centos|rhel|fedora|suse|sles|oracle|mint|arch/.test(os))
		return 'linux';
	return 'other';
}

export type GuestActionKind = 'keyboard' | 'tools';

export interface GuestAction {
	id: string;
	family: Exclude<GuestFamily, 'other'>;
	kind: GuestActionKind;
	label: string;
	/** Wordt getypt in de console (zonder Enter: jij controleert en drukt zelf op Enter). */
	command?: string;
	/** Geen commando: de backend koppelt de Tools-cd (vmrun installTools). */
	mountTools?: boolean;
	/** Waar je moet staan voor je dit uitvoert, en wat je nog moet doen. */
	note: string;
}

export const FAMILY_LABEL: Record<Exclude<GuestFamily, 'other'>, string> = {
	linux: 'Linux (Debian, Kali, Ubuntu)',
	freebsd: 'pfSense / FreeBSD',
	windows: 'Windows'
};

export const GUEST_ACTIONS: GuestAction[] = [
	{
		id: 'linux-keyboard',
		family: 'linux',
		kind: 'keyboard',
		label: 'Toetsenbord op Belgisch',
		command: 'sudo localectl set-x11-keymap be; setxkbmap be',
		note: 'Open eerst een terminal. Vraagt je sudo-wachtwoord; blijft ook na herstart.'
	},
	{
		id: 'linux-tools',
		family: 'linux',
		kind: 'tools',
		label: 'VMware Tools (open-vm-tools)',
		command: 'sudo apt update && sudo apt install -y open-vm-tools open-vm-tools-desktop',
		note: 'Open eerst een terminal; de VM heeft internet nodig. Herstart de VM daarna.'
	},
	{
		id: 'freebsd-keyboard',
		family: 'freebsd',
		kind: 'keyboard',
		label: 'Toetsenbord op Belgisch',
		command: 'kbdcontrol -l be',
		note: 'Kies in pfSense eerst 8 (Shell). Geldt tot de volgende herstart.'
	},
	{
		id: 'freebsd-tools',
		family: 'freebsd',
		kind: 'tools',
		label: 'VMware Tools (Open-VM-Tools)',
		command: 'pkg install -y pfSense-pkg-Open-VM-Tools',
		note: 'Kies in pfSense eerst 8 (Shell); pfSense heeft internet nodig.'
	},
	{
		id: 'windows-keyboard',
		family: 'windows',
		kind: 'keyboard',
		label: 'Toetsenbord op Belgisch',
		command:
			"$l = Get-WinUserLanguageList; $l.Insert(0, 'nl-BE'); Set-WinUserLanguageList $l -Force",
		note: 'Open eerst PowerShell. Daarna is nl-BE (Belgisch) de eerste invoertaal.'
	},
	{
		id: 'windows-tools',
		family: 'windows',
		kind: 'tools',
		label: 'VMware Tools-cd koppelen',
		mountTools: true,
		note: 'Daarna in Windows: Verkenner → dvd-station → setup64.exe.'
	}
];

/** Acties in volgorde: eerst die van het eigen besturingssysteem. */
export function actionsFor(family: GuestFamily): GuestAction[] {
	if (family === 'other') return GUEST_ACTIONS;
	return [
		...GUEST_ACTIONS.filter((a) => a.family === family),
		...GUEST_ACTIONS.filter((a) => a.family !== family)
	];
}
