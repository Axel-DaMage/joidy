// Ambient declaration for turndown-plugin-gfm (ships no types, v1.0.2).
// This file must stay a global script (no top-level import/export) so the
// `declare module` below is treated as an ambient declaration rather than a
// module augmentation. The package exposes NAMED exports only — both the
// CJS (`exports.gfm = …`) and the ESM (`export { gfm, … }`) builds lack a
// default export, and the production rolldown-vite build resolves the ESM
// field, so a default import fails at build time even though vitest's CJS
// interop would tolerate it. Each rule bundle is a (service) => void
// function, matching TurndownService.use()'s plugin signature.
declare module 'turndown-plugin-gfm' {
  import type TurndownService from 'turndown';
  type Plugin = (service: TurndownService) => void;
  export const gfm: Plugin;
  export const tables: Plugin;
  export const strikethrough: Plugin;
  export const taskListItems: Plugin;
  export const highlightedCodeBlock: Plugin;
}