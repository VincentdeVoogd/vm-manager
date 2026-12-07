import { describe, expect, it } from 'vitest';
import { parseTheme, readTheme } from './theme';

describe('thema', () => {
	it('kent alleen licht, donker en systeem', () => {
		expect(parseTheme('dark')).toBe('dark');
		expect(parseTheme('light')).toBe('light');
		expect(parseTheme('roze')).toBe('system');
		expect(parseTheme(null)).toBe('system');
	});

	it('valt terug op systeem als de opslag faalt', () => {
		const broken = {
			getItem: () => {
				throw new Error('geen toegang');
			}
		};
		expect(readTheme(broken)).toBe('system');
		expect(readTheme({ getItem: () => 'dark' })).toBe('dark');
	});
});
