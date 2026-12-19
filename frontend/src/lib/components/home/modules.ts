// ── Module carousel ────────────────────────────────────────────────────────
// Labels are resolved via i18n at render time; `label` here is the i18n key suffix.
// Shared between the dashboard page (which persists the selected moduleId in
// UserSettings) and ModuleCarousel (which renders the carousel).
export const MODULES = [
  { id: 'planta', label: 'planta' },
  { id: 'galaxia', label: 'galaxia' },
  { id: 'montana', label: 'montana' },
  { id: 'ciudad', label: 'ciudad' },
  { id: 'orbita', label: 'orbita' },
];
