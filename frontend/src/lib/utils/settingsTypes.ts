// Shared types for the SettingsPanel section components (#210).

export interface SystemConfig {
  gemini_api_key: string;
  obsidian_vault_path: string;
  daily_notes_folder: string;
  daily_notes_date_format: string;
  vault_inbox_folder: string;
  vault_templates_folder: string;
  public_url: string;
  vault_objectives_folder: string;
  vault_skills_folder: string;
  github_token: string;
  github_username: string;
  github_client_id: string;
  github_client_secret: string;
  google_client_id: string;
  google_client_secret: string;
  google_redirect_uri: string;
  openai_api_key: string;
  openai_base_url: string;
  llm_model: string;
  embedding_model: string;
  telegram_bot_token: string;
  telegram_allowed_user_id: string;
  git_sync_enabled: string;
  git_sync_commit_interval: string;
  git_sync_push_interval: string;
  git_sync_merge_strategy: string;
}
