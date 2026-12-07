// Voorwaarden om een VM te verwijderen (zelfde regels als de backend), zonder DOM: testbaar.

import { POWER_LABEL } from './format';
import type { VMDetail } from './types';

export interface DeleteCondition {
	label: string;
	ok: boolean;
	/** Wat je moet doen als ok false is */
	fix: string;
}

export function deleteConditions(vm: VMDetail): DeleteCondition[] {
	return [
		{
			label: 'De VM staat uit',
			ok: vm.power_state === 'off',
			fix: `Nu: ${POWER_LABEL[vm.power_state].toLowerCase()}. Sluit hem af of gebruik "Forceer uit".`
		},
		{
			label: 'Template-modus staat uit',
			ok: !vm.is_template,
			fix: 'Zet template-modus uit met "Geen template meer".'
		},
		{
			label: 'De VM is niet versleuteld',
			ok: !vm.encrypted,
			fix: 'Verwijder een versleutelde VM in VMware Workstation zelf.'
		},
		{
			label: 'Geen gekoppelde klonen die deze VM nodig hebben',
			ok: vm.linked_clones.length === 0,
			fix: `Verwijder eerst: ${vm.linked_clones.join(', ')}.`
		}
	];
}

/** Mag de knop "Definitief verwijderen" aan? Alle voorwaarden + exact de naam ingetypt. */
export function canDelete(vm: VMDetail, typedName: string): boolean {
	return deleteConditions(vm).every((c) => c.ok) && typedName === vm.name;
}
