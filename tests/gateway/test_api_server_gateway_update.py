"""POST/GET /v1/gateway/update (fork deljdlx): branch allow-list, own state files, detached spawn."""

import json
from unittest.mock import patch

import pytest

from gateway.platforms import api_server_gateway_update as updater


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    return tmp_path


def test_allowed_branches_default_to_the_current_one(home):
    with patch.object(updater, "current_branch", return_value="deljdlx"), \
            patch("hermes_cli.config.load_config_readonly", return_value={}):
        assert updater.allowed_branches() == ["deljdlx"]


def test_allowed_branches_from_config(home):
    cfg = {"api_server": {"update_branches": ["deljdlx", " next ", "", 3]}}
    with patch("hermes_cli.config.load_config_readonly", return_value=cfg):
        assert updater.allowed_branches() == ["deljdlx", "next"]


def test_start_refuses_a_branch_outside_the_list(home):
    with patch.object(updater, "allowed_branches", return_value=["deljdlx"]), patch("subprocess.Popen") as popen:
        with pytest.raises(ValueError):
            updater.start("main")
    popen.assert_not_called()
    assert not (home / ".api_update_state.json").exists()


def test_start_spawns_a_detached_update_with_its_own_files(home):
    with patch.object(updater, "allowed_branches", return_value=["deljdlx"]), \
            patch.object(updater, "current_branch", return_value="deljdlx"), \
            patch.object(updater, "current_commit", return_value="9e649ea"), \
            patch.object(updater, "_hermes_bin", return_value=["/bin/hermes"]), \
            patch("shutil.which", return_value=None), \
            patch("subprocess.Popen") as popen:
        state = updater.start("deljdlx")
    argv = popen.call_args.args[0]
    assert argv[:2] == ["bash", "-c"]
    assert "/bin/hermes update --branch deljdlx --yes" in argv[2]
    assert str(home / ".api_update_exit_code") in argv[2]
    assert popen.call_args.kwargs["start_new_session"] is True
    assert state["running"] is True and state["branch"] == "deljdlx"
    assert json.loads((home / ".api_update_state.json").read_text())["branch"] == "deljdlx"


def test_status_reports_the_finished_run_and_refuses_a_second_concurrent_one(home):
    (home / ".api_update_state.json").write_text(json.dumps({"branch": "deljdlx", "started_at": "x"}))
    with patch.object(updater, "allowed_branches", return_value=["deljdlx"]), \
            patch.object(updater, "current_branch", return_value="deljdlx"), \
            patch.object(updater, "current_commit", return_value="9e649ea"), \
            patch.object(updater, "_hermes_bin", return_value=["/bin/hermes"]):
        assert updater.status()["running"] is True
        assert updater.status()["commit"] == "9e649ea"
        with pytest.raises(RuntimeError):
            updater.start("deljdlx")
        (home / ".api_update_exit_code").write_text("0")
        (home / ".api_update_output.txt").write_text("done\n")
        state = updater.status()
    assert state["running"] is False and state["exit_code"] == 0 and state["output_tail"] == "done\n"
