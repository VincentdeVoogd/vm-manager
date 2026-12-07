// Opstarten: wachten tot de backend antwoordt. In de desktop-app start de backend tegelijk met
// het venster; de eerste seconden is er dus nog niets op de poort ("network"-fout). In dev
// geeft de Vite-proxy dan 502/503/504. (GET /api/setup zelf geeft nooit 5xx: problemen met
// vmrest staan in het antwoord.)

import { ApiError } from './api';
import type { SetupStatus } from './types';

export async function waitForSetup(
	getSetup: () => Promise<SetupStatus>,
	{
		attempts = 40,
		delayMs = 500,
		sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
	} = {}
): Promise<SetupStatus> {
	for (let i = 1; ; i++) {
		try {
			return await getSetup();
		} catch (err) {
			const starting =
				err instanceof ApiError && (err.code === 'network' || [502, 503, 504].includes(err.status));
			if (!starting || i >= attempts) throw err;
			await sleep(delayMs);
		}
	}
}
