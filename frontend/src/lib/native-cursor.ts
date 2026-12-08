// Muispijl van de VM als échte Windows-muispijl (CSS-cursor) in plaats van een tekenvlak dat
// in JavaScript achter de muis aan schuift.
//
// noVNC kiest die "fallback" zodra het toestel een touchscreen meldt (navigator.maxTouchPoints
// > 0). Op veel Windows-pc's (en via Extern bureaublad) is dat zo, ook als je gewoon een muis
// gebruikt. De nagetekende pijl loopt dan een paar beeldjes achter: dat voelt "vertraagd".
// Een CSS-cursor tekent Windows zelf, net als in VMware, dus zonder vertraging.
//
// noVNC heeft hier geen optie voor; we vervangen daarom het (interne) cursor-object van RFB.
// Getest met @novnc/novnc 1.7.0. Ontbreken de interne velden in een andere versie, dan doen
// we niets en blijft het gedrag van noVNC.

/** Zelfde methodes als noVNC's interne Cursor-klasse. */
export class NativeCursor {
	private target: HTMLElement | null = null;
	private readonly canvas = document.createElement('canvas');

	attach(target: HTMLElement): void {
		this.target = target;
		this.clear();
	}

	detach(): void {
		this.target = null;
	}

	change(rgba: ArrayLike<number>, hotx: number, hoty: number, w: number, h: number): void {
		if (!this.target) return;
		if (w === 0 || h === 0) {
			this.clear();
			return;
		}
		this.canvas.width = w;
		this.canvas.height = h;
		const ctx = this.canvas.getContext('2d');
		if (!ctx) return;
		ctx.putImageData(new ImageData(new Uint8ClampedArray(rgba), w, h), 0, 0);
		this.target.style.cursor = `url(${this.canvas.toDataURL()}) ${hotx} ${hoty}, default`;
	}

	clear(): void {
		if (this.target) this.target.style.cursor = 'none';
	}

	/** Alleen nodig voor de nagetekende pijl (aanraakgebaren); Windows volgt de muis zelf. */
	move(): void {}
}

interface RfbInternals {
	_cursor?: { detach(): void };
	_canvas?: HTMLElement;
}

/** Vervang de nagetekende pijl van noVNC. Meteen na `new RFB(...)` aanroepen. */
export function useNativeCursor(rfb: object): boolean {
	const r = rfb as RfbInternals;
	if (!r._cursor || !(r._canvas instanceof HTMLElement)) return false;
	r._cursor.detach();
	const cursor = new NativeCursor();
	cursor.attach(r._canvas);
	r._cursor = cursor;
	return true;
}
