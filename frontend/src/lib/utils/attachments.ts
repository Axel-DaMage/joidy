/**
 * Vault-native note attachments (#2495).
 *
 * Editor surfaces (toolbar buttons, paste/drag-drop in the raw textarea and
 * the WYSIWYG editor) upload media into the vault attachments dir so the
 * files travel with vault git sync (#768) and notes stay portable plain
 * markdown. When the vault is unavailable the same call falls back to the
 * legacy `/uploads` store so attachments never hard-fail.
 */
import { api, type UploadResult } from '$lib/api';
import { authorizeUploadUrls } from '$lib/utils/markdown';

/**
 * Upload a file preferring the vault target (`attachments/` inside the
 * vault). Falls back to the legacy `UPLOAD_DIR` target when the vault
 * target rejects the request (e.g. no vault configured).
 */
export async function uploadAttachment(file: File): Promise<UploadResult> {
  const isImage = file.type.startsWith('image/');
  try {
    return isImage ? await api.upload.image(file, 'vault') : await api.upload.file(file, 'vault');
  } catch {
    return isImage ? await api.upload.image(file) : await api.upload.file(file);
  }
}

/**
 * Markdown snippet for an uploaded attachment. Vault uploads carry a
 * server-built portable snippet (`![](attachments/x.png)`); the legacy
 * target keeps the absolute `/uploads/` URL.
 */
export function attachmentMarkdown(result: UploadResult): string {
  if (result.markdown) return result.markdown;
  return result.mime.startsWith('image/')
    ? `![${result.filename}](${result.url})`
    : `[${result.filename}](${result.url})`;
}

/**
 * HTML fragment for inserting an attachment into the TipTap document. The
 * `src`/`href` points at the API render URL with the session JWT appended
 * (`/uploads` and `/vault/files` are auth-gated, #1279/#2495); on
 * serialization `stripUploadAuth`/`stripVaultFileUrls` restore the portable
 * vault-relative markdown reference.
 */
export function attachmentHtml(result: UploadResult): string {
  const name = result.filename.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const url = result.url.replace(/"/g, '&quot;');
  const html = result.mime.startsWith('image/')
    ? `<img src="${url}" alt="${name}">`
    : `<a href="${url}">${name}</a>`;
  return authorizeUploadUrls(html);
}
