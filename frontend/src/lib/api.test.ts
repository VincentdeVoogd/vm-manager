import { describe, expect, it, vi } from 'vitest';
import { ApiError, createApi } from './api';

function fakeFetch(status: number, body: unknown) {
	return vi.fn(async () => new Response(JSON.stringify(body), { status }));
}

describe('createApi', () => {
	it('stuurt het token mee', async () => {
		const fetchFn = fakeFetch(200, []);
		await createApi('geheim', fetchFn).listVms();
		const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
		expect(url).toBe('/api/vms');
		expect(new Headers(init.headers).get('Authorization')).toBe('Bearer geheim');
	});

	it('POST een power-actie als JSON', async () => {
		const fetchFn = fakeFetch(200, { id: 'X', power_state: 'on' });
		await createApi('t', fetchFn).power('ABC123', 'start', true);
		const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
		expect(url).toBe('/api/vms/ABC123/power');
		expect(init.method).toBe('POST');
		expect(JSON.parse(init.body as string)).toEqual({ action: 'start', gui: true });
		expect(new Headers(init.headers).get('Content-Type')).toBe('application/json');
	});

	it('escapet het VM-id in de URL', async () => {
		const fetchFn = fakeFetch(200, {});
		await createApi('t', fetchFn).getVm('../x');
		const [url] = fetchFn.mock.calls[0] as unknown as [string];
		expect(url).toBe('/api/vms/..%2Fx');
	});

	it('zet backendfouten om naar ApiError met detail en code', async () => {
		const fetchFn = fakeFetch(409, {
			detail: "'pause' kan niet: de VM staat uit",
			code: 'action_not_allowed'
		});
		const err = await createApi('t', fetchFn)
			.power('X', 'pause')
			.catch((e) => e);
		expect(err).toBeInstanceOf(ApiError);
		expect(err.status).toBe(409);
		expect(err.code).toBe('action_not_allowed');
		expect(err.message).toContain('staat uit');
	});

	it('geeft een duidelijke melding bij 401 en als de backend niet bereikbaar is', async () => {
		const unauthorized = await createApi('fout', fakeFetch(401, { detail: 'x' }))
			.listVms()
			.catch((e) => e);
		expect(unauthorized.message).toContain('API-token');

		const down = vi.fn(async () => {
			throw new TypeError('fetch failed');
		});
		const err = await createApi('t', down)
			.listVms()
			.catch((e) => e);
		expect(err.status).toBe(0);
		expect(err.message).toContain('niet bereikbaar');
	});
});
