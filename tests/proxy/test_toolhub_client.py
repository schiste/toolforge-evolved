# SPDX-License-Identifier: GPL-3.0-or-later
"""Small direct-unit coverage for backend.toolhub helpers not exercised elsewhere."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "proxy"))

from backend import toolhub  # noqa: E402


def test_wikimedia_global_user_id_skips_blank_uid_and_falls_through_to_empty():
    # The matching identity is found (provider "wikimedia"), but its uid is
    # blank, so the loop must continue past it rather than returning early,
    # and finish with the trailing "" when nothing else matches either.
    profile = {
        "social_auth": [
            {"provider": "wikimedia", "uid": "   "},
            {"provider": "other", "uid": "999"},
        ]
    }
    assert toolhub.wikimedia_global_user_id(profile) == ""


@pytest.mark.parametrize(
    ("status", "expected_error"),
    [(401, toolhub.ToolhubAuthError), (403, toolhub.ToolhubAPIError)],
)
def test_stored_grant_distinguishes_authentication_from_write_rejection(monkeypatch, status, expected_error):
    grant = toolhub.ToolhubToken(user_id=1, access_token="stored-token")
    monkeypatch.setattr(toolhub, "_grant_for_user", lambda _user_id: grant)

    def rejected_request(*_args, **_kwargs):
        raise toolhub.ToolhubAPIError(status, {"message": "upstream rejection"})

    monkeypatch.setattr(toolhub, "request_with_token", rejected_request)
    with pytest.raises(expected_error):
        toolhub.api_request(1, "POST", "/api/tools/", json={"name": "example"})
