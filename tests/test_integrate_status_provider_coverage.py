"""`voyager integrate status` must not crash on providers the CLI accepts.

`cmd_integrate_status` validates its positional argument against eight
providers (codex, claude, grok, zcode, cursor, kiro, antigravity, dsh), but
`check_integration_status()` only knew the four keys of ``PROVIDER_CONFIG``
and indexed it directly.  Asking about antigravity / zcode / cursor / kiro
raised ``KeyError`` and the command died with a traceback instead of
reporting that those providers have no `integrate install` surface.

These tests pin the accepted-by-CLI set against what the status path can
actually answer.
"""

from __future__ import annotations

import json

from voyager.cli import main
from voyager.skill import PROVIDER_CONFIG, check_integration_status

#: The provider names `cmd_integrate_status` accepts (cli.py VALID_PROVIDERS).
CLI_ACCEPTED = ["codex", "claude", "grok", "zcode", "cursor", "kiro",
                "antigravity", "dsh"]


def test_status_answers_every_provider_the_cli_accepts(tmp_path):
    rows = check_integration_status(providers=CLI_ACCEPTED,
                                    home=tmp_path / "home")
    assert [r["provider"] for r in rows] == CLI_ACCEPTED
    for r in rows:
        assert r["installed"], "a row must still carry a display name"
        assert r["startup_status"] in {"Y", "H", "A", "N"}, r
        assert isinstance(r["skill"], dict)
        assert isinstance(r["mcp"], dict)
        if r["provider"] not in PROVIDER_CONFIG:
            # No `integrate install` surface exists for these, so the honest
            # answer is "nothing registered" rather than a fabricated hook.
            assert r["mcp"]["registered"] is False
            assert r["hook"]["registered"] is False
            assert r["startup_status"] == "N"


def test_integrate_status_cli_does_not_traceback_for_antigravity(tmp_path,
                                                                capsys):
    rc = main(["integrate", "status", "antigravity",
               "--home", str(tmp_path / "home"), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert [row["provider"] for row in payload] == ["antigravity"]
    assert payload[0]["startup_status"] == "N"
