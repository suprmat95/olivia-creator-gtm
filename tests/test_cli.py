import pytest
from typer.testing import CliRunner

from gtm.cli import PENDING, app

STAGES = [
    "discover", "prefilter", "enrich", "agency", "metrics", "classify",
    "score", "draft", "sync", "report", "purge", "roster",
]  # fmt: skip

runner = CliRunner()
pytestmark = pytest.mark.usefixtures("no_dotenv")


def test_help_lists_every_stage():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for stage in STAGES:
        assert stage in result.output


@pytest.mark.parametrize("stage", sorted(PENDING))
def test_pending_stage_accepts_options_and_says_so(stage):
    result = runner.invoke(app, [stage, "--limit", "5", "--dry-run"])
    assert result.exit_code == 1
    assert f"non implementato (arriva in {PENDING[stage][1]})" in result.output


def test_limit_must_be_positive():
    assert runner.invoke(app, ["discover", "--limit", "0"]).exit_code == 2
