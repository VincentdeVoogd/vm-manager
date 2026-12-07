// Thema: licht, donker of volgens Windows ("systeem"). De kleuren zelf staan in app.css
// (light-dark()); hier zetten we alleen data-theme op <html>. app.html doet hetzelfde al
// vóór de eerste weergave, zodat er bij het starten niets wit flitst.

export type Theme = 'system' | 'light' | 'dark';

export const THEMES: { value: Theme; label: string }[] = [
	{ value: 'system', label: 'Systeem' },
	{ value: 'light', label: 'Licht' },
	{ value: 'dark', label: 'Donker' }
];

const KEY = 'vmm.theme';

export function parseTheme(value: unknown): Theme {
	return value === 'light' || value === 'dark' ? value : 'system';
}

export function readTheme(storage: Pick<Storage, 'getItem'> = localStorage): Theme {
	try {
		return parseTheme(storage.getItem(KEY));
	} catch {
		return 'system';
	}
}

export function applyTheme(theme: Theme, root: HTMLElement = document.documentElement): void {
	if (theme === 'system') delete root.dataset.theme;
	else root.dataset.theme = theme;
	try {
		localStorage.setItem(KEY, theme);
	} catch {
		// opslag niet beschikbaar: alleen voor deze sessie
	}
}
