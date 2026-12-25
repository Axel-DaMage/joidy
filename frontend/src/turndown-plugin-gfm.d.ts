// Ambient declaration for turndown-plugin-gfm (ships no types, v1.0.2).
// This file must stay a global script (no top-level import/export) so the
// `declare module` below is treated as an ambient declaration rather than a
// module augmentation. The plugin object exposes the GFM rule bundles as
// (service) => void functions, matching TurndownService.use()'s signature.
declare module 'turndown-plugin-gfm' {
  import type TurndownService from 'turndown';
  type Plugin = (service: TurndownService) => void;
  const turndownPluginGfm: {
    gfm: Plugin;
    gfmTables: Plugin;
    gfmStrikethrough: Plugin;
    gfmTaskListItems: Plugin;
  };
  export default turndownPluginGfm;
}