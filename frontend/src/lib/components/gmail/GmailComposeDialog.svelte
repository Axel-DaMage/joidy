<script lang="ts">
  /**
   * Modal compose surface — the narrow-screen fallback (#2090). On desktop the
   * page uses GmailComposeDock instead; both share GmailComposeForm.
   */
  import ModalDialog from '$lib/components/ModalDialog.svelte';
  import GmailComposeForm from './GmailComposeForm.svelte';
  import type { GmailSendInput } from '$lib/api';
  import { t } from 'svelte-i18n';

  interface Props {
    open: boolean;
    /** Reply/forward prefill — applied once when the dialog opens. */
    prefill?: { to?: string; cc?: string; subject?: string; body?: string } | null;
    sending?: boolean;
    onClose: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSend: (payload: GmailSendInput) => void;
  }

  const { open = false, prefill = null, sending = false, onClose, onSend }: Props = $props();
</script>

<ModalDialog open={open} title={$t('gmail.compose')} size="lg" onClose={onClose}>
  <GmailComposeForm {open} {prefill} {sending} {onClose} {onSend} />
</ModalDialog>
