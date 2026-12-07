// Minimale types voor noVNC 1.7.0 (het pakket levert zelf geen TypeScript-types).
// Alleen wat we gebruiken; zie node_modules/@novnc/novnc/docs/API.md.

declare module '@novnc/novnc' {
	export interface RFBOptions {
		shared?: boolean;
		credentials?: { username?: string; password?: string; target?: string };
		wsProtocols?: string[];
	}

	export default class RFB extends EventTarget {
		constructor(target: HTMLElement, urlOrChannel: string | WebSocket, options?: RFBOptions);
		viewOnly: boolean;
		focusOnClick: boolean;
		clipViewport: boolean;
		scaleViewport: boolean;
		resizeSession: boolean;
		showDotCursor: boolean;
		background: string;
		qualityLevel: number;
		compressionLevel: number;
		readonly capabilities: { power: boolean };
		disconnect(): void;
		sendCredentials(credentials: { password: string }): void;
		sendKey(keysym: number, code: string | null, down?: boolean): void;
		sendCtrlAltDel(): void;
		focus(options?: FocusOptions): void;
		blur(): void;
		clipboardPasteFrom(text: string): void;
	}
}
