// Weergavekeuzes die bewaard blijven (localStorage): ingeklapte zijbalken.

const KEY = 'vmm.layout';

interface LayoutPrefs {
	/** Linker zijbalk (VM-lijst) ingeklapt tot een smalle strook */
	vmListCollapsed: boolean;
	/** Rechterkolom op de VM-pagina (netwerk, snapshots) ingeklapt */
	detailsCollapsed: boolean;
}

const DEFAULTS: LayoutPrefs = { vmListCollapsed: false, detailsCollapsed: false };

function load(): LayoutPrefs {
	try {
		const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(KEY) : null;
		const parsed = raw ? (JSON.parse(raw) as Partial<LayoutPrefs>) : {};
		return {
			vmListCollapsed: parsed.vmListCollapsed === true,
			detailsCollapsed: parsed.detailsCollapsed === true
		};
	} catch {
		return { ...DEFAULTS };
	}
}

class Layout {
	#prefs = $state<LayoutPrefs>(load());

	get vmListCollapsed() {
		return this.#prefs.vmListCollapsed;
	}
	get detailsCollapsed() {
		return this.#prefs.detailsCollapsed;
	}

	toggleVmList() {
		this.#set({ vmListCollapsed: !this.#prefs.vmListCollapsed });
	}
	toggleDetails() {
		this.#set({ detailsCollapsed: !this.#prefs.detailsCollapsed });
	}

	#set(change: Partial<LayoutPrefs>) {
		this.#prefs = { ...this.#prefs, ...change };
		try {
			localStorage.setItem(KEY, JSON.stringify(this.#prefs));
		} catch {
			// privémodus of vol: dan alleen voor deze sessie
		}
	}
}

export const layout = new Layout();
