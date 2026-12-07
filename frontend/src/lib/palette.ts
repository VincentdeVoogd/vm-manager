// Command palette (Ctrl+K): opdrachten opbouwen en filteren, zonder DOM (dus testbaar).

import { actionsFor, POWER_LABEL } from './format';
import type { PowerAction, VMSummary } from './types';

export type CommandRun =
	| { kind: 'goto'; path: string }
	| { kind: 'power'; vmId: string; action: PowerAction; gui: boolean; confirm?: string }
	| { kind: 'refresh' };

export interface Command {
	id: string;
	group: 'Navigatie' | "VM's" | 'Acties';
	label: string;
	/** Rechts in grijs, bv. de status van een VM */
	hint?: string;
	/** Extra zoekwoorden (niet getoond) */
	keywords?: string;
	run: CommandRun;
}

/** Paden zijn relatief aan de app; de component maakt er met resolve() echte links van. */
export function buildCommands(vms: VMSummary[]): Command[] {
	const commands: Command[] = [
		{
			id: 'nav:machines',
			group: 'Navigatie',
			label: 'Machines',
			hint: 'overzicht',
			keywords: 'vms lijst',
			run: { kind: 'goto', path: '/machines' }
		},
		{
			id: 'nav:networks',
			group: 'Navigatie',
			label: 'Netwerkkaart',
			keywords: 'netwerken vmnet nat bridged host-only',
			run: { kind: 'goto', path: '/networks' }
		},
		{
			id: 'refresh',
			group: 'Navigatie',
			label: 'Status vernieuwen',
			keywords: 'herladen refresh',
			run: { kind: 'refresh' }
		}
	];
	const sorted = [...vms].sort((a, b) => a.name.localeCompare(b.name, 'nl'));
	for (const vm of sorted) {
		commands.push({
			id: `open:${vm.id}`,
			group: "VM's",
			label: vm.name,
			hint: POWER_LABEL[vm.power_state] + (vm.is_template ? ' · template' : ''),
			keywords: `open ${vm.guest_os ?? ''}`,
			run: { kind: 'goto', path: `/machines/${vm.id}` }
		});
	}
	for (const vm of sorted) {
		for (const b of actionsFor(vm.power_state)) {
			commands.push({
				id: `power:${vm.id}:${b.action}:${b.gui ? 'gui' : ''}`,
				group: 'Acties',
				label: `${b.label}: ${vm.name}`,
				hint: POWER_LABEL[vm.power_state],
				run: {
					kind: 'power',
					vmId: vm.id,
					action: b.action,
					gui: b.gui ?? false,
					confirm: b.confirm
				}
			});
		}
	}
	return commands;
}

const normalize = (s: string) => s.toLowerCase().normalize('NFD').replace(/\p{Diacritic}/gu, '');

/** Alle woorden van de zoekterm moeten voorkomen (in naam of zoekwoorden).
 *  Zonder zoekterm: alleen navigatie en VM's (acties pas als je typt, anders te veel).
 *  Volgorde: eerst waar de naam met de zoekterm begint, daarna de rest; groepen blijven bij
 *  elkaar zodat de lijst rustig blijft. */
export function filterCommands(commands: Command[], query: string, limit = 50): Command[] {
	const words = normalize(query).split(/\s+/).filter(Boolean);
	if (words.length === 0) return commands.filter((c) => c.group !== 'Acties').slice(0, limit);

	const q = words.join(' ');
	const scored: { c: Command; score: number; index: number }[] = [];
	commands.forEach((c, index) => {
		const label = normalize(c.label);
		const haystack = `${label} ${normalize(c.keywords ?? '')}`;
		if (!words.every((w) => haystack.includes(w))) return;
		const name = c.group === 'Acties' ? label.slice(label.indexOf(': ') + 2) : label;
		const score = label.startsWith(q) || name.startsWith(q) ? 0 : 1;
		scored.push({ c, score, index });
	});
	const groupOrder = { "VM's": 0, Acties: 1, Navigatie: 2 } as const;
	scored.sort(
		(a, b) =>
			groupOrder[a.c.group] - groupOrder[b.c.group] || a.score - b.score || a.index - b.index
	);
	return scored.slice(0, limit).map((s) => s.c);
}
