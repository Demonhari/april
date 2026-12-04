"""The flat, explicit surface available to the local WebView.

pywebview recursively exposes public API objects. Never hand it the application
controller: its account, Keychain, stores and runtimes are private native state.
Only the named owner-facing operations below are exported.
"""

UI_METHODS = frozenset("""
accept_work add_reminder add_work_item approve_external_action approve_git_change
archive_chat attach_library calculate capture_screen change_schedule choose_files
choose_workspace clear_workspace connect connect_app connect_extension connect_images
connect_sync copy_text create_schedule delete_chat delete_library disable_background
disable_browser disable_execution disconnect disconnect_app disconnect_extension
disconnect_images disconnect_sync document_history edit_message enable_background
enable_browser enable_execution end_voice export_file export_project finish_reminder
fork_chat get_document import_library import_project interrupt_voice link_project_file
list_sync_projects manage_usage move_chat new_chat open_link prepare_external_action
prepare_git_change project_files refresh_models reindex_library remember_message
remove_file remove_work_item rename_chat restore_document retry review_file_edit
revise_document run_work_item save_document save_file_edit save_image save_preferences
save_project search_library send set_project_retrieval speak_text start_voice state
steer_work stop stop_speech sync_project view_image work_details
memory_state set_auto_memory save_memory review_memory get_conversation_summary
set_work_dependencies get_work_plan get_resume_plan resume_ready_work configure_monitor monitor_events
project_knowledge_sources search_project_knowledge read_project_range
list_skills get_skill save_skill delete_skill extension_tools set_extension_tools refresh_extension
connect_oauth_extension cancel_oauth_signin
artifact_templates get_artifact_template preview_artifact ocr_library_pdf
enable_code_workspace disable_code_workspace code_files code_read code_save code_git
code_checkpoints code_remove_checkpoint code_rollback run_code_task preview_document enable_history_encryption
diagnostics export_diagnostics check_for_updates configure_auto_sync
list_desktop_apps enable_desktop disable_desktop clear_browser_profile voice_settings
save_voice_settings finish_voice_utterance transcribe_audio enable_desktop_apps
code_readiness prepare_code_publish approve_code_publish code_publish_followup resume_work
image_preferences save_image_preferences attach_generated_image preview_exported_artifact attach_artifact_preview
open_image_editor prepare_image_edit voice_health
start_artifact_review next_artifact_review save_reviewed_artifact
export_account_profile review_account_profile apply_account_profile profile_import_conflicts
connect_oauth_app connection_health export_provider_setup
setup_overview export_dependency_bootstrap export_runtime_bootstrap enable_code_execution
code_publications code_publication_checks check_connection check_connections provider_setup_guide
connect_remote_worker disconnect_remote_worker remote_worker_jobs remote_worker_schedules
submit_remote_job submit_remote_schedule set_remote_schedule cancel_remote_job remove_remote_job
remove_remote_schedule import_remote_result configure_remote_result_import check_remote_results_now
open_interactive_preview close_interactive_preview preview_frame preview_input
""".split())


class NativeAPI:
    def __init__(self, controller):
        for name in UI_METHODS:
            operation = getattr(controller, name)
            if not callable(operation):
                raise TypeError("The native UI operation is not callable: " + name)
            setattr(self, name, operation)
