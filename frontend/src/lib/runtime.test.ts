import { describe, expect, it, vi } from 'vitest';
import { ApiError, createApi } from './api';
import {
	backendLocation,
	browserRuntime,
	desktopRuntime,
	loginCodeFromHash,
	PENDING_LOGIN_KEY,
	takePendingLoginCode,
	TOKEN_KEY
} from './runtime';
import { waitForSetup } from './startup';
import type { SetupStatus } from './types';

const loc = { protocol: 'http:', host: 'localhost:5173' };

describe('runtime', () => {
	it('desktop: backend op 127.0.0.1 met de gegeven poort', () => {
		const rt = desktopRuntime({ port: 51234, token: 'x'.repeat(32) });
		expect(rt.base).toBe('http://127.0.0.1:51234');
		expect(backendLocation(rt, loc)).toEqual({ protocol: 'http:', host: '127.0.0.1:51234' });
	});

	it('browser: zelfde origin als de pagina', () => {
		expect(backendLocation({ base: '', token: 't', desktop: false }, loc)).toBe(loc);
	});

	it('weigert rare poorten of een te kort token', () => {
		expect(() => desktopRuntime({ port: 80, token: 'x'.repeat(32) })).toThrow();
		expect(() => desktopRuntime({ port: 1.5, token: 'x'.repeat(32) })).toThrow();
		expect(() => desktopRuntime({ port: 50000, token: 'kort' })).toThrow();
	});

	it('createApi leest token en base pas bij elk verzoek', async () => {
		let token = 'eerst';
		let base = '/api';
		const fetchFn = vi.fn(async () => new Response('{}', { status: 200 }));
		const client = createApi(
			() => token,
			fetchFn,
			() => base
		);
		token = 'later';
		base = 'http://127.0.0.1:5000/api';
		await client.getSetup();
		const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
		expect(url).toBe('http://127.0.0.1:5000/api/setup');
		expect(new Headers(init.headers).get('Authorization')).toBe('Bearer later');
	});

	it('setVmrest stuurt gebruiker en wachtwoord met PUT', async () => {
		const fetchFn = vi.fn(async () => new Response('{}', { status: 200 }));
		await createApi('t', fetchFn).setVmrest('vince', 'Geheim1!');
		const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
		expect(url).toBe('/api/setup/vmrest');
		expect(init.method).toBe('PUT');
		expect(JSON.parse(init.body as string)).toEqual({ user: 'vince', password: 'Geheim1!' });
	});
});

describe('waitForSetup', () => {
	const ok = { ready: true } as SetupStatus;
	const sleep = async () => {};

	it('wacht tot de backend opgestart is', async () => {
		const get = vi
			.fn()
			.mockRejectedValueOnce(new ApiError(0, 'network', 'x'))
			.mockRejectedValueOnce(new ApiError(502, null, 'proxy'))
			.mockResolvedValue(ok);
		expect(await waitForSetup(get, { sleep })).toBe(ok);
		expect(get).toHaveBeenCalledTimes(3);
	});

	it('geeft andere fouten meteen door', async () => {
		const get = vi.fn().mockRejectedValue(new ApiError(401, null, 'token'));
		await expect(waitForSetup(get, { sleep })).rejects.toThrow('token');
		expect(get).toHaveBeenCalledTimes(1);
	});

	it('geeft op na het maximum aantal pogingen', async () => {
		const get = vi.fn().mockRejectedValue(new ApiError(0, 'network', 'weg'));
		await expect(waitForSetup(get, { attempts: 3, sleep })).rejects.toThrow('weg');
		expect(get).toHaveBeenCalledTimes(3);
	});
});

describe('openen in de browser', () => {
	const code = 'a'.repeat(43);
	const storage = () => {
		const data = new Map<string, string>();
		return {
			getItem: (k: string) => data.get(k) ?? null,
			setItem: (k: string, v: string) => void data.set(k, v),
			removeItem: (k: string) => void data.delete(k)
		};
	};

	it('herkent alleen een geldige login-code in het fragment', () => {
		expect(loginCodeFromHash(`#login=${code}`)).toBe(code);
		expect(loginCodeFromHash('#login=kort')).toBeNull();
		expect(loginCodeFromHash(`#login=${code}&x=1`)).toBeNull();
		expect(loginCodeFromHash('')).toBeNull();
	});

	it('klaargezette code is eenmalig en wordt gevalideerd', () => {
		const store = storage();
		store.setItem(PENDING_LOGIN_KEY, code);
		expect(takePendingLoginCode(store)).toBe(code);
		expect(takePendingLoginCode(store)).toBeNull();
		store.setItem(PENDING_LOGIN_KEY, '"><script>');
		expect(takePendingLoginCode(store)).toBeNull();
		expect(takePendingLoginCode(null)).toBeNull();
	});

	it('wisselt de code in en bewaart het token', async () => {
		const store = storage();
		const fetchFn = vi.fn(
			async () => new Response(JSON.stringify({ token: 'geheim-token' }), { status: 200 })
		);
		const rt = await browserRuntime({ code, storage: store, envToken: 'dev', fetchFn });
		expect(rt).toEqual({ base: '', token: 'geheim-token', desktop: false });
		expect(store.getItem(TOKEN_KEY)).toBe('geheim-token');
		expect(fetchFn).toHaveBeenCalledWith(
			'/auth/browser-login',
			expect.objectContaining({ method: 'POST', body: JSON.stringify({ code }) })
		);
	});

	it('verlopen code: fout met de tekst van de backend', async () => {
		const fetchFn = vi.fn(
			async () => new Response(JSON.stringify({ detail: 'Deze link is verlopen' }), { status: 401 })
		);
		await expect(browserRuntime({ code, storage: null, envToken: '', fetchFn })).rejects.toThrow(
			'verlopen'
		);
	});

	it('zonder code: env-token (dev), anders het bewaarde token', async () => {
		const store = storage();
		store.setItem(TOKEN_KEY, 'bewaard');
		expect((await browserRuntime({ code: null, storage: store, envToken: 'dev' })).token).toBe('dev');
		expect((await browserRuntime({ code: null, storage: store, envToken: '' })).token).toBe(
			'bewaard'
		);
	});
});
