"""Keep the optional Qt runtime isolated from the CLI tests."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES = [
    "test_drop_folder_dedup_and_background_progress",
    "test_manual_srt_batch_links_and_status",
    "test_srt_links_restored_after_restart",
    "test_preview_displays_video_frames",
    "test_switching_drafts_and_rendering_one_edited_clip",
    "test_individual_caption_visibility_preserves_srt_and_other_clips",
    "test_preferences_preserve_existing_config_and_validate_colors",
    "test_watch_reuses_stability_checks_and_stops",
    "test_edited_caption_keeps_words_when_reflowing",
    "test_caption_tools_and_manual_line_breaks",
    "test_youtube_upload_button_and_local_readiness",
    "test_clip_upload_state_and_studio_shortcut",
    "test_in_app_update_check_and_confirmed_download",
    "test_upload_resolution_actions_and_remote_preflight",
    "test_quick_publish_respects_saved_defaults_and_confirmation",
    "test_youtube_dialogs_require_consent_and_audience",
    "test_channel_brand_presets_restore_and_preserve_distinct_styles",
    "test_stop_confirmation_and_new_work_after_cancel",
    "test_close_during_work_confirm_exit_or_cancel",
    "test_title_preview_reacts_without_rerendering",
    "test_title_candidate_selection_uses_saved_data",
    "test_candidate_review_dialog_selection_and_worker_handoff",
    "test_remove_and_restore_queue_and_results",
    "test_history_management_dialog",
]


@pytest.mark.parametrize("case", CASES)
def test_desktop_workflow(case):
    if importlib.util.find_spec("PySide6") is None:
        pytest.skip("Install requirements-desktop.txt to run the desktop checks")
    # The native Qt application and its worker threads are process-scoped.
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", f"tests/desktop_checks.py::{case}"],
                            cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace", timeout=40)
    assert result.returncode == 0, result.stdout + result.stderr
