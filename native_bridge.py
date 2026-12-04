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
""".split())


class NativeAPI:
    def __init__(self, controller):
        for name in UI_METHODS:
            operation = getattr(controller, name)
            if not callable(operation):
                raise TypeError("The native UI operation is not callable: " + name)
            setattr(self, name, operation)
