"""Tests for how main.py wires the OAuth store to its clients file (ADR-029)."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest

import oauth_store
from oauth_store import OAuthStore


@pytest.fixture()
def import_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Callable[[str | None], tuple[ModuleType, list[str | None]]]]:
    """Return a function that imports main.py afresh and tells what store it built.

    main.py builds its store when it is imported.  The store it gets here
    records the path it was given and keeps everything in memory, so the
    default path, which belongs to the container, is never read or written.
    """
    paths: list[str | None] = []

    class _RecordingStore(OAuthStore):
        def __init__(self, clients_file: str | None = None) -> None:
            paths.append(clients_file)
            super().__init__()

    monkeypatch.setattr(oauth_store, "OAuthStore", _RecordingStore)
    monkeypatch.setenv("MCP_SERVER_URL", "https://mcp.example.com")
    monkeypatch.setenv("MCP_API_KEY", "test-secret")
    monkeypatch.setenv("OAUTH_USERS_FILE", str(tmp_path / "oauth_users.json"))
    monkeypatch.delenv("OAUTH_CLIENTS_FILE", raising=False)

    def _import(clients_file: str | None) -> tuple[ModuleType, list[str | None]]:
        if clients_file is not None:
            monkeypatch.setenv("OAUTH_CLIENTS_FILE", clients_file)
        sys.modules.pop("main", None)
        return importlib.import_module("main"), paths

    yield _import
    sys.modules.pop("main", None)


class TestClientsFileSetting:
    """main.py gives its store the path in OAUTH_CLIENTS_FILE."""

    def test_store_gets_the_configured_path(
        self,
        import_main: Callable[[str | None], tuple[ModuleType, list[str | None]]],
        clients_file: Path,
    ) -> None:
        """The one store main.py builds is given the path the setting holds."""
        main, paths = import_main(str(clients_file))

        assert paths == [str(clients_file)]
        assert main.CLIENTS_FILE == str(clients_file)

    def test_default_path_is_in_the_state_directory(
        self,
        import_main: Callable[[str | None], tuple[ModuleType, list[str | None]]],
    ) -> None:
        """Without the setting the file is the one the Compose volume holds."""
        _, paths = import_main(None)

        assert paths == ["/app/state/oauth_clients.json"]


class TestUnknownClientPageWiring:
    """The app main.py builds has the page of ADR-030, on its own store."""

    def test_unknown_client_gets_the_page_and_a_registered_one_does_not(
        self,
        import_main: Callable[[str | None], tuple[ModuleType, list[str | None]]],
        clients_file: Path,
    ) -> None:
        """A browser gets the page for an unknown client only."""
        from mcp.shared.auth import OAuthClientInformationFull
        from starlette.testclient import TestClient

        main, _ = import_main(str(clients_file))
        main.store.save_client(
            OAuthClientInformationFull(
                client_id="known-client",
                client_secret="secret",
                redirect_uris=["https://client.example.com/callback"],
                scope="read",
            ),
        )
        params = {
            "response_type": "code",
            "redirect_uri": "https://client.example.com/callback",
            "code_challenge": "challenge",
        }
        with TestClient(
            main.mcp.streamable_http_app(),
            base_url=main.SERVER_URL,
            follow_redirects=False,
        ) as client:
            unknown = client.get(
                "/authorize",
                params={**params, "client_id": "unknown-client"},
                headers={"accept": "text/html"},
            )
            known = client.get(
                "/authorize",
                params={**params, "client_id": "known-client"},
                headers={"accept": "text/html"},
            )

        assert unknown.status_code == 400
        assert "Connection no longer valid" in unknown.text
        assert known.status_code == 302
