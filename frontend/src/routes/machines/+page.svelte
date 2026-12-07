<script lang="ts">
	import { POWER_COLOR, POWER_LABEL, vmSubtitle } from '#lib/format.ts';
	import { vmStore } from '#lib/state.svelte.ts';
	import { resolve } from '$app/paths';

	const counts = $derived({
		total: vmStore.vms.length,
		on: vmStore.vms.filter((v) => v.power_state === 'on').length,
		other: vmStore.vms.filter((v) => ['paused', 'suspended'].includes(v.power_state)).length
	});
</script>

<svelte:head><title>Machines · VM Manager</title></svelte:head>

<div class="page">
	<div class="head">
		<div>
			<h1>Machines</h1>
			<p>
				{counts.total} VM's · {counts.on} actief{counts.other
					? ` · ${counts.other} gepauzeerd/gesuspend`
					: ''}
			</p>
		</div>
		<button class="btn" onclick={() => vmStore.refresh()}>Vernieuwen</button>
	</div>

	{#if vmStore.vms.length}
		<div class="card table-wrap">
			<table>
				<thead>
					<tr><th scope="col">Naam</th><th scope="col">Status</th><th scope="col">Systeem</th></tr>
				</thead>
				<tbody>
					{#each vmStore.vms as vm (vm.id)}
						<tr>
							<td><a href={resolve('/machines/[id]', { id: vm.id })}>{vm.name}</a></td>
							<td>
								<span class="status">
									<span class="dot" style:background={POWER_COLOR[vm.power_state].dot}></span>
									<span style:color={POWER_COLOR[vm.power_state].text}>{POWER_LABEL[vm.power_state]}</span>
								</span>
							</td>
							<td class="muted">{vmSubtitle(vm)}{vm.encrypted ? ' · versleuteld' : ''}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</div>

<style>
	.page {
		display: flex;
		flex-direction: column;
		gap: 16px;
		max-width: 1100px;
	}
	.head {
		display: flex;
		align-items: flex-end;
		justify-content: space-between;
		gap: 12px;
		flex-wrap: wrap;
	}
	h1 {
		font-size: 22px;
	}
	p {
		margin: 4px 0 0;
		color: var(--muted);
	}
	.table-wrap {
		overflow-x: auto;
	}
	table {
		width: 100%;
		border-collapse: collapse;
	}
	th,
	td {
		text-align: left;
		padding: 10px 16px;
		border-bottom: 1px solid var(--border);
	}
	th {
		font-size: 12px;
		font-weight: 600;
		color: var(--subtle);
		text-transform: uppercase;
		letter-spacing: 0.04em;
	}
	tr:last-child td {
		border-bottom: 0;
	}
	td a {
		font-weight: 600;
		text-decoration: none;
	}
	.status {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		font-weight: 500;
	}
	.muted {
		color: var(--muted);
	}
</style>
