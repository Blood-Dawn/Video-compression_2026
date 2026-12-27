"""
tests/server/test_advanced_view.py

Guards the Advanced view layout: the Simple | Advanced switch, video quality inside the
settings groups, and the Start/Stop bar that stays on screen.
"""

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture(scope="module")
def client():
    from surveillance.server.app import app
    return app.test_client()


@pytest.fixture(scope="module")
def html(client):
    return client.get("/").get_data(as_text=True)


def test_switch_names_both_views(html):
    assert 'class="vs-simple">Simple<' in html and 'class="vs-adv">Advanced<' in html


def test_video_quality_sits_in_the_settings_panel(html):
    panel = html.index('id="advanced-panel"')
    assert panel < html.index('id="codec-select"') < html.index("<!-- /advanced-panel -->")


def test_start_and_stop_share_the_run_bar(html):
    bar = html[html.index('id="run-bar"'):html.index("<!-- /run-bar -->")]
    for element in ('id="run-summary"', 'id="btn-start"', 'id="btn-stop"'):
        assert element in bar


@pytest.mark.parametrize("name", ["css/advanced.css", "js/advanced.js"])
def test_assets_load(client, html, name):
    assert name in html
    assert client.get("/static/" + name).status_code == 200
