import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vitest/config';

// Backend (FastAPI) draait lokaal; in dev proxy't Vite /api ernaartoe, zodat de browser
// alles op één origin ziet en CORS niet in de weg zit.
const BACKEND = process.env.VMM_BACKEND_URL ?? 'http://127.0.0.1:8765';

export default defineConfig({
	plugins: [
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},
			// Statische SPA: later kan Tauri deze bestanden rechtstreeks laden.
			adapter: adapter({ fallback: 'index.html' })
		})
	],
	server: {
		host: '127.0.0.1', // nooit op 0.0.0.0
		port: 5173,
		strictPort: true,
		proxy: {
			// ws: ook de console-WebSocket (noVNC) doorgeven.
			'/api': { target: BACKEND, changeOrigin: true, ws: true },
			'/health': { target: BACKEND, changeOrigin: true }
		}
	},
	test: {
		include: ['src/**/*.test.ts'],
		environment: 'node'
	}
});
