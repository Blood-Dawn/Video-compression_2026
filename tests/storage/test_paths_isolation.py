"""The suite-wide fixtures must keep tests off the developer's real user directories."""

import sys

from surveillance.storage import paths


def test_user_dirs_are_redirected_into_the_test_folder(tmp_path):
    for fn in (paths.data_dir, paths.config_dir, paths.cache_dir, paths.camera_frames_dir):
        assert tmp_path in fn().parents


def test_modules_that_bound_state_file_by_name_are_isolated(tmp_path):
    from surveillance.events import zones_config

    assert tmp_path in zones_config.state_file("zones_config.json").parents


def test_real_paths_module_is_still_the_one_in_sys_modules():
    assert sys.modules["surveillance.storage.paths"] is paths
