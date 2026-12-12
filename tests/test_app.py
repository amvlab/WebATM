"""Integration tests for the Flask application and its HTTP routes.

These build the real app via :func:`WebATM.app.create_app` (which constructs a
``BlueSkyProxy`` but never opens a network connection) and exercise the routes
through Flask's test client.
"""

import logging

import pytest

from WebATM.app import create_app
from WebATM.proxy import set_bluesky_proxy


@pytest.fixture
def app_and_client():
    app, socketio = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as client:
        yield app, client
    # create_app registers its proxy globally; reset to avoid cross-test bleed.
    set_bluesky_proxy(None)


@pytest.fixture
def client(app_and_client):
    return app_and_client[1]


class TestAppFactory:
    def test_create_app_returns_app_and_socketio(self):
        app, socketio = create_app()
        assert app is not None
        assert socketio is not None
        assert hasattr(app, "bluesky_proxy")
        set_bluesky_proxy(None)

    def test_app_exposes_session_manager(self):
        from WebATM.server import SessionManager

        app, socketio = create_app()
        try:
            assert isinstance(app.session_manager, SessionManager)
        finally:
            set_bluesky_proxy(None)

    def test_integrated_hook_disabled_by_default(self, monkeypatch):
        # Without WEBATM_INTEGRATED=1 the optional extension package is never
        # imported, so it must not appear in sys.modules just from create_app().
        import sys

        monkeypatch.delenv("WEBATM_INTEGRATED", raising=False)
        sys.modules.pop("webatm_integrated", None)
        app, socketio = create_app()
        try:
            assert "webatm_integrated" not in sys.modules
        finally:
            set_bluesky_proxy(None)

    def test_integrated_hook_enabled_without_package_is_safe(self, monkeypatch):
        # With the flag on but the (separate) package not installed, the hook is
        # best-effort: it logs a warning and never breaks app construction.
        monkeypatch.setenv("WEBATM_INTEGRATED", "1")
        app, socketio = create_app()
        try:
            assert app is not None
            assert hasattr(app, "session_manager")
        finally:
            set_bluesky_proxy(None)


class TestCreateConfiguredApp:
    """The shared bootstrap used by start_WebATM and the wsgi entry points."""

    def test_defaults_to_localhost(self, monkeypatch):
        from WebATM.main import create_configured_app

        monkeypatch.delenv("BLUESKY_SERVER_HOST", raising=False)
        app, socketio = create_configured_app()
        try:
            assert app.bluesky_proxy.server_ip == "localhost"
            assert socketio is not None
        finally:
            set_bluesky_proxy(None)

    def test_env_var_sets_server_ip(self, monkeypatch):
        from WebATM.main import create_configured_app

        monkeypatch.setenv("BLUESKY_SERVER_HOST", "10.1.2.3")
        app, _ = create_configured_app()
        try:
            assert app.bluesky_proxy.server_ip == "10.1.2.3"
        finally:
            set_bluesky_proxy(None)

    def test_explicit_host_beats_env_var(self, monkeypatch):
        from WebATM.main import create_configured_app

        monkeypatch.setenv("BLUESKY_SERVER_HOST", "10.1.2.3")
        app, _ = create_configured_app("192.168.0.9")
        try:
            assert app.bluesky_proxy.server_ip == "192.168.0.9"
        finally:
            set_bluesky_proxy(None)

    def test_blank_env_var_falls_back_to_localhost(self, monkeypatch):
        """A blank host would be dialled as ``tcp://:11000`` and find no node."""
        from WebATM.main import create_configured_app

        monkeypatch.setenv("BLUESKY_SERVER_HOST", "")
        app, _ = create_configured_app()
        try:
            assert app.bluesky_proxy.server_ip == "localhost"
        finally:
            set_bluesky_proxy(None)


class TestWebBindAddress:
    def test_defaults(self, monkeypatch):
        from WebATM.main import web_bind_address

        monkeypatch.delenv("WEB_HOST", raising=False)
        monkeypatch.delenv("WEB_PORT", raising=False)
        assert web_bind_address() == ("localhost", 8082)
        assert web_bind_address("0.0.0.0", 9000) == ("0.0.0.0", 9000)

    def test_env_vars_win(self, monkeypatch):
        from WebATM.main import web_bind_address

        monkeypatch.setenv("WEB_HOST", "0.0.0.0")
        monkeypatch.setenv("WEB_PORT", " 9123 ")
        assert web_bind_address() == ("0.0.0.0", 9123)

    def test_blank_env_vars_use_the_defaults(self, monkeypatch):
        """``WEB_PORT=`` crashed; ``WEB_HOST=`` bound every interface."""
        from WebATM.main import web_bind_address

        monkeypatch.setenv("WEB_HOST", "")
        monkeypatch.setenv("WEB_PORT", "")
        assert web_bind_address() == ("localhost", 8082)


class TestWsgiEntryPoints:
    """The gunicorn entry scripts must build a configured app on import."""

    @pytest.mark.parametrize("script_name", ["wsgi.py", "wsgi_integrated.py"])
    def test_script_builds_app(self, script_name, monkeypatch, tmp_path):
        import importlib.util
        from pathlib import Path

        # Pin WEBATM_INTEGRATED to "0" (setdefault in wsgi_integrated.py then
        # leaves it alone, and monkeypatch restores it afterwards) so neither
        # script registers the integrated extensions during the test.
        monkeypatch.setenv("WEBATM_INTEGRATED", "0")
        monkeypatch.setenv("BLUESKY_SERVER_HOST", "wsgi.test.host")

        script = Path(__file__).parent.parent / "script" / script_name
        spec = importlib.util.spec_from_file_location(f"test_{script.stem}", script)
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
            assert module.app.bluesky_proxy.server_ip == "wsgi.test.host"
            assert module.socketio is not None
        finally:
            set_bluesky_proxy(None)


class TestHealthAndStatus:
    def test_health_returns_200(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "healthy"

    def test_status_returns_200(self, client):
        resp = client.get("/status")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["status"] == "healthy"
        assert "bluesky_server" in body
        assert "session_info" in body

    def test_status_reports_active_sessions(self, client):
        """demo-deploy reads session_info.active_sessions for capacity checks."""
        body = client.get("/status").get_json()
        assert body["session_info"] == {"active_sessions": 0}


class TestServerConfigRoutes:
    def test_get_server_config(self, client):
        resp = client.get("/api/server/config")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["server_ip"] == "localhost"
        assert body["is_connected"] is False

    def test_server_status_route(self, client):
        resp = client.get("/api/server/status")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["status"] == "success"
        assert "running" in body
        assert body["hostname"] == "localhost"

    def test_server_status_with_explicit_hostname(self, client):
        resp = client.get("/api/server/status?hostname=example.test")
        assert resp.status_code == 200
        assert resp.get_json()["hostname"] == "example.test"

    @pytest.mark.parametrize("hostname", [123, ["h"], {"host": "x"}, True])
    def test_server_status_rejects_non_string_hostname(self, client, hostname):
        """A non-string JSON hostname is a 400, not a 500 from the probe.

        Regression test: these used to hit socket.connect_ex with the raw
        value and surface as a 500 leaking the TypeError text.
        """
        resp = client.post("/api/server/status", json={"hostname": hostname})
        assert resp.status_code == 400
        body = resp.get_json()
        assert body["status"] == "error"
        assert body["message"] == "hostname must be a string"

    def test_server_status_null_hostname_falls_back(self, client):
        resp = client.post("/api/server/status", json={"hostname": None})
        assert resp.status_code == 200
        assert resp.get_json()["hostname"] == "localhost"


def _fake_proxy_class(created, start_client=None):
    """Build a minimal BlueSkyProxy stand-in recording construction and calls."""

    class FakeProxy:
        def __init__(self):
            self.socketio = None
            self.connected_clients = None
            self.server_ip = None
            self.running = False
            self.tracked_nodes = {}
            self.started_with = None
            created.append(self)

        def start_client(self, hostname=None):
            if start_client is not None:
                start_client(self, hostname)
                return
            self.started_with = hostname
            self.tracked_nodes = {"node-1": {}}

        def stop_client(self, context="disconnect"):
            self.running = False

        def close(self):
            pass

    return FakeProxy


class TestServerConfigConnect:
    """POST /api/server/config: fresh proxy per connect, wiring carried over."""

    def test_post_config_replaces_proxy_and_connects(self, app_and_client, monkeypatch):
        import WebATM.proxy as proxy_pkg
        from WebATM.proxy import get_bluesky_proxy

        app, client = app_and_client
        created: list = []
        monkeypatch.setattr(proxy_pkg, "BlueSkyProxy", _fake_proxy_class(created))
        old_proxy = app.bluesky_proxy
        old_proxy.connected_clients = 3

        resp = client.post("/api/server/config", json={"server_ip": "10.0.0.5"})

        assert resp.status_code == 200
        body = resp.get_json()
        assert body["success"] is True
        assert body["server_ip"] == "10.0.0.5"

        assert len(created) == 1
        new_proxy = created[0]
        assert new_proxy is not old_proxy
        assert app.bluesky_proxy is new_proxy
        assert get_bluesky_proxy() is new_proxy  # global follows the swap
        assert new_proxy.started_with == "10.0.0.5"
        assert new_proxy.server_ip == "10.0.0.5"
        assert new_proxy.socketio is old_proxy.socketio
        assert new_proxy.connected_clients == 3
        # Subscriber registration is start_client's own job now (covered by
        # tests/test_connection_manager.py), so the route only connects.

    @pytest.mark.parametrize("server_ip", [None, 123, ["10.0.0.5"], {"ip": "x"}])
    def test_post_config_rejects_non_string_server_ip(
        self, app_and_client, monkeypatch, server_ip
    ):
        """A non-string server_ip is a 400 before any proxy teardown.

        Regression test: these used to crash on .strip() and return a 500
        claiming "Failed to connect to server: ... has no attribute 'strip'".
        """
        import WebATM.proxy as proxy_pkg

        app, client = app_and_client
        created: list = []
        monkeypatch.setattr(proxy_pkg, "BlueSkyProxy", _fake_proxy_class(created))
        old_proxy = app.bluesky_proxy

        resp = client.post("/api/server/config", json={"server_ip": server_ip})

        assert resp.status_code == 400
        body = resp.get_json()
        assert body["success"] is False
        assert body["error"] == "server_ip must be a string"
        # The existing connection must be untouched: no new proxy, no swap.
        assert created == []
        assert app.bluesky_proxy is old_proxy

    def test_post_config_blank_server_ip_defaults_to_localhost(
        self, app_and_client, monkeypatch
    ):
        import WebATM.proxy as proxy_pkg

        app, client = app_and_client
        created: list = []
        monkeypatch.setattr(proxy_pkg, "BlueSkyProxy", _fake_proxy_class(created))
        monkeypatch.setattr(proxy_pkg, "register_subscribers", lambda proxy: None)

        resp = client.post("/api/server/config", json={"server_ip": "   "})

        assert resp.status_code == 200
        assert resp.get_json()["server_ip"] == "localhost"
        assert created[0].started_with == "localhost"

    def test_post_config_connect_failure_returns_500(self, app_and_client, monkeypatch):
        import WebATM.proxy as proxy_pkg

        app, client = app_and_client
        created: list = []

        def boom(proxy, hostname):
            raise RuntimeError("connection refused")

        monkeypatch.setattr(
            proxy_pkg, "BlueSkyProxy", _fake_proxy_class(created, start_client=boom)
        )

        resp = client.post("/api/server/config", json={"server_ip": "10.0.0.5"})

        assert resp.status_code == 500
        body = resp.get_json()
        assert body["success"] is False
        assert "connection refused" in body["error"]
        # Even on failure the app keeps a usable proxy attribute.
        assert app.bluesky_proxy is created[0]

    def test_success_message_names_the_actual_host(self, app_and_client, monkeypatch):
        import WebATM.proxy as proxy_pkg

        app, client = app_and_client
        created: list = []
        monkeypatch.setattr(proxy_pkg, "BlueSkyProxy", _fake_proxy_class(created))

        resp = client.post("/api/server/config", json={"server_ip": "10.0.0.5"})

        assert "10.0.0.5" in resp.get_json()["message"]

    def test_node_timeout_stops_proxy_under_connect_lock(
        self, app_and_client, monkeypatch
    ):
        # The failed-connect teardown must serialize on the same connect_lock
        # every other connect/disconnect path holds; unserialized, it can run a
        # second teardown concurrently with a connect that already replaced
        # and closed this proxy.
        import WebATM.proxy as proxy_pkg
        from WebATM.proxy import connect_lock
        from WebATM.server import routes as routes_mod

        app, client = app_and_client
        created: list = []
        stopped: list = []
        # start_client leaves tracked_nodes empty: connect "succeeds" but no
        # BlueSky nodes ever appear.
        FakeProxy = _fake_proxy_class(created, start_client=lambda p, h: None)
        FakeProxy.stop_client = lambda self, context="disconnect": stopped.append(
            (context, connect_lock.locked())
        )
        monkeypatch.setattr(proxy_pkg, "BlueSkyProxy", FakeProxy)
        monkeypatch.setattr(routes_mod, "_wait_for_nodes", lambda proxy: False)

        resp = client.post("/api/server/config", json={"server_ip": "10.0.0.5"})

        assert resp.status_code == 500
        assert "No BlueSky nodes detected" in resp.get_json()["error"]
        assert stopped == [("disconnect", True)]

    def test_node_timeout_stands_down_when_proxy_was_replaced(
        self, app_and_client, monkeypatch
    ):
        # A concurrent connect that swaps in its own proxy during the node wait
        # already stopped and closed this one; the timed-out request must not
        # tear it down a second time.
        import WebATM.proxy as proxy_pkg
        from WebATM.server import routes as routes_mod

        app, client = app_and_client
        created: list = []
        stopped: list = []
        FakeProxy = _fake_proxy_class(created, start_client=lambda p, h: None)
        FakeProxy.stop_client = lambda self, context="disconnect": stopped.append(
            context
        )
        monkeypatch.setattr(proxy_pkg, "BlueSkyProxy", FakeProxy)

        def replace_proxy_then_time_out(proxy):
            app.bluesky_proxy = object()  # a newer connect took over
            return False

        monkeypatch.setattr(routes_mod, "_wait_for_nodes", replace_proxy_then_time_out)

        resp = client.post("/api/server/config", json={"server_ip": "10.0.0.5"})

        assert resp.status_code == 500
        assert stopped == []


class TestWaitForNodes:
    def test_returns_true_immediately_when_nodes_present(self):
        from WebATM.server.routes import _wait_for_nodes

        class Proxy:
            tracked_nodes = {"node-1": {}}

        assert _wait_for_nodes(Proxy(), timeout=0.0) is True

    def test_returns_false_after_timeout(self):
        from WebATM.server.routes import _wait_for_nodes

        class Proxy:
            tracked_nodes: dict = {}

        assert _wait_for_nodes(Proxy(), timeout=0.05, poll_interval=0.01) is False

    def test_picks_up_nodes_appearing_mid_wait(self):
        from WebATM.server.routes import _wait_for_nodes

        class Proxy:
            def __init__(self):
                self.polls = 0

            @property
            def tracked_nodes(self):
                self.polls += 1
                return {"node-1": {}} if self.polls >= 3 else {}

        assert _wait_for_nodes(Proxy(), timeout=5.0, poll_interval=0.01) is True


class TestCommandRoute:
    def test_send_command_returns_result(self, client):
        # No BlueSky client connected, so send_command returns success=False.
        resp = client.post("/api/simulation/command", json={"command": "CRE KL204"})
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["command"] == "CRE KL204"
        assert body["success"] is False

    def test_send_command_with_empty_json(self, client):
        resp = client.post("/api/simulation/command", json={})
        assert resp.status_code == 200
        assert resp.get_json()["command"] == ""

    def test_send_command_without_json_body(self, client):
        # A body-less POST must be treated like an empty command, not bubble
        # Flask's UnsupportedMediaType into a 500.
        resp = client.post("/api/simulation/command")
        assert resp.status_code == 200
        assert resp.get_json()["command"] == ""


class TestNavdataSearch:
    @pytest.fixture
    def navdata_db(self, tmp_path, monkeypatch):
        """Build a tiny real navdata index (same schema as script/navdata)
        and point the search route at it."""
        import sqlite3

        from WebATM.server import routes as routes_module

        db_path = tmp_path / "navdata.sqlite"
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE navaids ("
            "id INTEGER PRIMARY KEY, kind TEXT NOT NULL, ident TEXT NOT NULL, "
            "name TEXT NOT NULL DEFAULT '', lat REAL NOT NULL, lon REAL NOT NULL, "
            "score REAL NOT NULL DEFAULT 0, rank INTEGER NOT NULL DEFAULT 0, "
            "iata TEXT NOT NULL DEFAULT '', muni TEXT NOT NULL DEFAULT '')"
        )
        conn.execute(
            "CREATE VIRTUAL TABLE navaids_fts USING fts5("
            "ident, name, iata, muni, content='navaids', content_rowid='id', "
            "tokenize='unicode61')"
        )
        rows = [
            (
                "airport",
                "KORD",
                "Chicago O'Hare International",
                41.98,
                -87.90,
                9.0,
                5,
                "ORD",
                "Chicago",
            ),
            (
                "airport",
                "ENAN",
                "Andenes Airport, Andoya",
                69.29,
                16.14,
                4.0,
                3,
                "ANX",
                "Andenes",
            ),
            (
                "airport",
                "KSEA",
                "Seattle Tacoma International",
                47.45,
                -122.31,
                8.0,
                5,
                "SEA",
                "Seattle",
            ),
            ("waypoint", "NOTGA", "", 50.0, 5.0, 0.0, 0, "", ""),
            ("airport", "LSZH", "Zürich Airport", 47.46, 8.55, 5.0, 5, "ZRH", "Zurich"),
            (
                "airport",
                "LEMG",
                "Málaga Airport",
                36.67,
                -4.50,
                5.0,
                5,
                "AGP",
                "Málaga",
            ),
            # Decoys for the old ASCII-only tokenizer, which split "Málaga"
            # into the prefixes "M" + "laga" and "Zürich" into "Z" + "rich".
            ("airport", "MX01", "Lagarto Airport", 20.0, -100.0, 3.0, 3, "", "Mérida"),
            ("airport", "ZZ01", "Richfield Zone", 40.0, -100.0, 3.0, 3, "", ""),
        ]
        conn.executemany(
            "INSERT INTO navaids (kind, ident, name, lat, lon, score, rank, iata, muni) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.execute(
            "INSERT INTO navaids_fts (rowid, ident, name, iata, muni) "
            "SELECT id, ident, name, iata, muni FROM navaids"
        )
        conn.commit()
        conn.close()
        monkeypatch.setattr(routes_module, "NAVDATA_DB", db_path)
        return db_path

    def test_empty_query_returns_empty_results(self, client):
        resp = client.get("/api/navdata/search?q=")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["success"] is True
        assert body["results"] == []

    def test_missing_db_returns_503(self, client, tmp_path, monkeypatch):
        # With no navdata index built, the route degrades to 503 (the UI
        # shows "navdata not available") rather than erroring.
        from WebATM.server import routes as routes_module

        monkeypatch.setattr(routes_module, "NAVDATA_DB", tmp_path / "missing.sqlite")
        resp = client.get("/api/navdata/search?q=KSEA")
        assert resp.status_code == 503
        assert resp.get_json()["success"] is False

    def test_prefix_search_matches(self, client, navdata_db):
        resp = client.get("/api/navdata/search?q=KSE")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["success"] is True
        assert [r["ident"] for r in body["results"]] == ["KSEA"]

    @pytest.mark.parametrize(
        ("query", "expected_ident"),
        [
            # Uppercase FTS5 operator keywords must be treated as literal
            # prefixes, not syntax: "OR" is the natural mid-typing state of
            # "ORD", "AND" of "ANDENES", "NOT" of "NOTGA".
            ("OR", "KORD"),
            ("AND", "ENAN"),
            ("NOT", "NOTGA"),
        ],
    )
    def test_operator_keywords_search_as_literals(
        self, client, navdata_db, query, expected_ident
    ):
        resp = client.get(f"/api/navdata/search?q={query}")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["success"] is True
        assert expected_ident in [r["ident"] for r in body["results"]]

    def test_multi_token_query_with_operator_word(self, client, navdata_db):
        # "Chicago OR" (mid-typing "Chicago ORD") must not 500 either.
        resp = client.get("/api/navdata/search?q=Chicago%20OR")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["success"] is True
        assert [r["ident"] for r in body["results"]] == ["KORD"]

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            # An accented word is one token; FTS5 folds the diacritic, so it
            # matches with or without the accent, in any case.
            ("Zürich", ["LSZH"]),
            ("zurich", ["LSZH"]),
            ("ZÜR", ["LSZH"]),
            ("Zu\u0308rich", ["LSZH"]),  # decomposed (NFD) u-umlaut
            ("Málaga", ["LEMG"]),
            ("Malaga", ["LEMG"]),
        ],
    )
    def test_accented_query_matches_whole_word(
        self, client, navdata_db, query, expected
    ):
        resp = client.get("/api/navdata/search", query_string={"q": query})
        assert resp.status_code == 200
        assert [r["ident"] for r in resp.get_json()["results"]] == expected

    @pytest.mark.parametrize("query", ["_", "'\"", "東京", "ü*"])
    def test_odd_queries_do_not_error(self, client, navdata_db, query):
        resp = client.get("/api/navdata/search", query_string={"q": query})
        assert resp.status_code == 200
        assert resp.get_json()["success"] is True

    def test_kind_filter(self, client, navdata_db):
        resp = client.get("/api/navdata/search?q=NOT&kind=airport")
        assert resp.status_code == 200
        assert resp.get_json()["results"] == []


class TestAircraftModels:
    def test_models_route(self, client):
        resp = client.get("/api/aircraft/models")
        # Either the directory is missing (404) or it lists models (200).
        assert resp.status_code in (200, 404)
        assert "models" in resp.get_json()


class TestBlueSkyFileStatus:
    def test_filestatus_unconfigured(self, client):
        resp = client.get("/api/bluesky/filestatus")
        assert resp.status_code == 200
        assert resp.get_json()["configured"] is False

    def test_upload_without_base_path_configured(self, client):
        resp = client.post("/api/bluesky/upload/scenario")
        assert resp.status_code == 400
        assert resp.get_json()["success"] is False

    def test_browse_without_base_path_configured(self, client):
        resp = client.get("/api/bluesky/browse/scenario")
        assert resp.status_code == 400

    def test_invalid_file_type_after_configuring(self, client, tmp_path):
        # Configure a real base path, then probe an invalid file type.
        resp = client.post(
            "/api/bluesky/configure-base-path", json={"base_path": str(tmp_path)}
        )
        assert resp.status_code == 200
        bad = client.get("/api/bluesky/browse/bogustype")
        assert bad.status_code == 400


class TestConfigureBasePath:
    def test_missing_base_path(self, client):
        resp = client.post("/api/bluesky/configure-base-path", json={})
        assert resp.status_code == 400

    def test_nonexistent_path(self, client):
        resp = client.post(
            "/api/bluesky/configure-base-path",
            json={"base_path": "/no/such/path/exists/xyz"},
        )
        assert resp.status_code == 400

    @pytest.mark.parametrize("base_path", [None, 123, ["/tmp"], {"path": "/tmp"}])
    def test_rejects_non_string_base_path(self, client, base_path):
        """A non-string base_path is a 400, not a 500."""
        resp = client.post(
            "/api/bluesky/configure-base-path", json={"base_path": base_path}
        )
        assert resp.status_code == 400
        body = resp.get_json()
        assert body["success"] is False
        assert body["error"] == "base_path must be a string"

    def test_valid_path_creates_subdirs(self, client, tmp_path):
        resp = client.post(
            "/api/bluesky/configure-base-path", json={"base_path": str(tmp_path)}
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["success"] is True
        assert (tmp_path / "scenario").is_dir()
        assert (tmp_path / "plugins").is_dir()

    def test_locked_base_path_refuses_reconfiguration(self, client, tmp_path):
        # The integrated build fixes the base path to BlueSky's working
        # directory and locks it; a manual reconfigure must not divert
        # uploads away from where the bundled server reads them.
        app = client.application
        app.bluesky_base_path = str(tmp_path / "bluesky")
        app.bluesky_base_path_locked = True

        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        resp = client.post(
            "/api/bluesky/configure-base-path", json={"base_path": str(elsewhere)}
        )

        assert resp.status_code == 403
        assert resp.get_json()["success"] is False
        assert app.bluesky_base_path == str(tmp_path / "bluesky")


class TestErrorHandling:
    def test_unknown_route_returns_404(self, client):
        # The catch-all exception handler must not mask routine HTTP errors:
        # an unmatched route stays a 404, not a 500.
        resp = client.get("/no/such/route/xyz")
        assert resp.status_code == 404

    def test_wrong_method_returns_405(self, client):
        # /health is GET-only; POSTing it is a 405, not a 500.
        resp = client.post("/health")
        assert resp.status_code == 405

    @pytest.mark.parametrize(
        "url",
        [
            "/api/simulation/command",
            "/api/server/config",
            "/api/bluesky/configure-base-path",
        ],
    )
    @pytest.mark.parametrize("body", ["[1]", '"abc"', "7"])
    def test_non_object_json_body_is_not_a_500(self, client, monkeypatch, url, body):
        import WebATM.proxy as proxy_pkg

        # An ignored body means "connect to localhost"; keep that off the network.
        monkeypatch.setattr(proxy_pkg, "BlueSkyProxy", _fake_proxy_class([]))
        resp = client.post(url, data=body, content_type="application/json")
        assert resp.status_code < 500

    def test_unhandled_exception_returns_json_500_and_logs_traceback(
        self, app_and_client, caplog
    ):
        """An unexpected error must leave a traceback in the logs."""
        app, client = app_and_client

        @app.route("/boom-test-route")
        def boom():
            raise ValueError("boom for the error-handler test")

        with caplog.at_level(logging.ERROR, logger="WebATM.app"):
            resp = client.get("/boom-test-route")

        assert resp.status_code == 500
        assert resp.get_json() == {"error": "Internal server error"}
        assert "Unhandled exception handling GET /boom-test-route" in caplog.text
        assert "ValueError: boom for the error-handler test" in caplog.text
        assert "Traceback" in caplog.text


class TestDisconnect:
    def test_disconnect_when_not_running(self, client):
        resp = client.post("/api/server/disconnect")
        assert resp.status_code == 200
        assert resp.get_json()["success"] is True

    def test_disconnect_stops_running_proxy_under_connect_lock(
        self, app_and_client, monkeypatch
    ):
        # A disconnect must serialize on the same connect_lock the
        # /api/server/config route and the integrated auto-start hold while
        # connecting; otherwise it can stop a proxy whose start_client() is
        # still mid-flight (the connect then completes on a dead proxy).
        from WebATM.proxy import connect_lock
        from WebATM.server import routes as routes_mod

        app, client = app_and_client
        monkeypatch.setattr(routes_mod.time, "sleep", lambda s: None)

        stopped: list[tuple[str, bool]] = []
        proxy = app.bluesky_proxy
        proxy.running = True
        # Record that the lock is actually held when stop_client runs.
        proxy.stop_client = lambda context="disconnect": stopped.append(
            (context, connect_lock.locked())
        )

        resp = client.post("/api/server/disconnect")

        assert resp.status_code == 200
        assert resp.get_json()["success"] is True
        assert stopped == [("manual", True)]

    def test_disconnect_waits_for_inflight_connect(self, app_and_client, monkeypatch):
        # With connect_lock held (a connect in progress), the disconnect
        # must block until the lock is released instead of interleaving.
        import threading

        from WebATM.proxy import connect_lock
        from WebATM.server import routes as routes_mod

        app, client = app_and_client
        monkeypatch.setattr(routes_mod.time, "sleep", lambda s: None)

        events: list[str] = []
        proxy = app.bluesky_proxy
        proxy.running = True
        proxy.stop_client = lambda context="disconnect": events.append("stopped")

        # A fresh client for the thread: the fixture's context-managed client
        # must not be driven from another thread.
        thread_client = app.test_client()
        connect_lock.acquire()  # simulate an in-flight connect
        try:
            t = threading.Thread(
                target=lambda: thread_client.post("/api/server/disconnect")
            )
            t.start()
            t.join(timeout=0.3)
            assert events == []  # still waiting on the lock
        finally:
            events.append("connect finished")
            connect_lock.release()
        t.join(timeout=2)
        assert events == ["connect finished", "stopped"]
