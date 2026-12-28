<script lang="ts">
	import { createIconPickerStore } from '$lib/stores/iconPicker';
	import DynamicIcon from './DynamicIcon.svelte';
	import { Search } from '$lib/icons';
	import { t } from 'svelte-i18n';

	interface Props {
		selected?: string;
		color?: string;
		// eslint-disable-next-line no-unused-vars -- type-position param name is documentation
		onSelect: (icon: string) => void;
	}

	const { selected = '', color, onSelect }: Props = $props();

	const picker = createIconPickerStore();
	const { searchTerm, visibleIcons, filteredAll } = picker;

	function select(icon: string) {
		onSelect(icon);
	}
</script>

<div class="icon-picker">
	<div class="search-box">
		<Search size={16} class="search-icon" />
		<input
			type="text"
			placeholder={$t('iconPicker.searchPlaceholder')}
			aria-label={$t('iconPicker.searchPlaceholder')}
			bind:value={$searchTerm}
			onfocus={() => picker.visibleLimit.set(150)}
		/>
		<span class="count">{$filteredAll.length}</span>
	</div>

	<div class="icon-grid scrollbar-hide" role="listbox" aria-label={$t('iconPicker.title')} onscroll={(e) => picker.handleScroll(e)}>
		{#each $visibleIcons as icon (icon)}
			<button
				type="button"
				class={['icon-btn', { active: selected === icon }]}
				role="option"
				aria-selected={selected === icon}
				onclick={() => select(icon)}
				title={icon}
				aria-label={icon}
			>
				<DynamicIcon name={icon} size={20} {color} />
			</button>
		{/each}

		{#if $visibleIcons.length < $filteredAll.length}
			<div class="loading-trigger">...</div>
		{/if}
	</div>
</div>

<style>
	.icon-picker {
		display: flex;
		flex-direction: column;
		gap: 12px;
		height: 100%;
		min-height: 0;
	}

	.search-box {
		display: flex;
		align-items: center;
		width: 100%;
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: var(--r);
		padding: 0 12px;
		transition: border-color var(--t-fast, 0.15s);
		box-sizing: border-box;
	}

	.search-box:focus-within {
		border-color: var(--accent);
	}


	input:focus-visible {
		outline: 2px solid var(--xp);
		outline-offset: 2px;
	}

	input {
		flex: 1;
		background: transparent;
		border: none;
		padding: 10px 8px;
		color: var(--text-primary);
		outline: none;
		font-family: inherit;
		font-size: 12px;
		box-sizing: border-box;
	}

	.count {
		font-size: 0.7rem;
		color: var(--text-muted);
		flex-shrink: 0;
	}

	.icon-grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(44px, 1fr));
		gap: 8px;
		overflow-y: auto;
		flex: 1;
		min-height: 0;
		padding: 4px;
		align-content: start;
	}

	.icon-btn {
		aspect-ratio: 1;
		display: flex;
		align-items: center;
		justify-content: center;
		background: var(--bg);
		border: 1px solid var(--border-light);
		border-radius: var(--r);
		color: var(--text-muted);
		cursor: pointer;
		transition: all var(--t-fast, 0.15s);
	}

	.icon-btn:hover {
		background: var(--hover);
		color: var(--text-primary);
		border-color: var(--border);
	}

	.icon-btn.active {
		background: color-mix(in srgb, var(--accent) 18%, transparent);
		color: var(--text-primary);
		border-color: var(--accent);
	}

	.loading-trigger {
		grid-column: 1 / -1;
		text-align: center;
		padding: 20px;
		color: var(--text-muted);
		opacity: 0.6;
	}

	/* Hide scrollbar for Chrome, Safari and Opera */
	.scrollbar-hide::-webkit-scrollbar {
		display: none;
	}

	/* Hide scrollbar for IE, Edge and Firefox */
	.scrollbar-hide {
		-ms-overflow-style: none; /* IE and Edge */
		scrollbar-width: none; /* Firefox */
	}
</style>
