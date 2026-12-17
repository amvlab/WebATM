"""Tests for WebATM.server.socket_handlers via the Socket.IO test client."""

import pytest

from WebATM.app import create_app
from WebATM.proxy import set_bluesky_proxy


@pytest.fixture
def sio():
    app, socketio = create_app()
    app.config.update(TESTING=True)
    client = socketio.test_client(app)
    try:
        yield app, socketio, client
    finally:
        if client.is_connected():
            client.disconnect()
        set_bluesky_proxy(None)


class TestConnectDisconnect:
    def test_connect_sends_initial_data(self, sio):
        app, socketio, client = sio
        assert client.is_connected()
        events = {pkt["name"] for pkt in client.get_received()}
        assert "initial_data" in events

    def test_connect_increments_client_count(self, sio):
        app, socketio, client = sio
        assert app.bluesky_proxy.connected_clients == 1

    def test_disconnect_decrements_client_count(self, sio):
        app, socketio, client = sio
        client.disconnect()
        assert app.bluesky_proxy.connected_clients == 0

    def test_disconnect_untracked_session_does_not_decrement(self, sio):
        """A connection whose session was never tracked (rejected at connect)
        must not decrement the counter another client incremented."""
        app, socketio, client = sio
        assert app.bluesky_proxy.connected_clients == 1
        app.session_manager.active_sessions.clear()
        client.disconnect()
        assert app.bluesky_proxy.connected_clients == 1


class TestConnectShapeEnvelopes:
    def test_connect_sends_scoped_shape_envelopes(self, sio):
        """Every new connection gets complete poly/polyline envelopes (empty
        here — no active node) so a reconnecting browser can prune shapes
        deleted while it was away."""
        app, socketio, client = sio
        received = {pkt["name"]: pkt["args"] for pkt in client.get_received()}
        assert received["poly"][0] == {"polys": {}}
        assert received["polyline"][0] == {"polys": {}}

    def test_connect_sends_active_node_shapes_to_new_client(self, sio):
        """The connecting client receives the active node's stored shapes."""
        app, socketio, client = sio
        proxy = app.bluesky_proxy

        class FakeClient:
            act_id = b"\x01\x02"

        proxy.bluesky_client = FakeClient()
        proxy.running = True
        proxy.was_connected = True
        node_id = FakeClient.act_id.hex()
        proxy.tracked_nodes[node_id] = {"node_id": FakeClient.act_id}
        shapes = {"polys": {"zone1": {"lat": [52.0], "lon": [4.0]}}}
        proxy.poly_data_by_node[node_id] = shapes
        waypoints = [{"name": "ALPHA", "lat": 52.0, "lon": 4.0}]
        proxy.custom_wpts_by_node[node_id] = waypoints

        second = socketio.test_client(app)
        try:
            received = {pkt["name"]: pkt["args"] for pkt in second.get_received()}
            assert received["poly"][0] == shapes
            assert received["polyline"][0] == {"polys": {}}
            # DEFWPT waypoints cannot be re-requested from BlueSky, so the
            # proxy's stored list is what a (re)loading browser is shown.
            assert received["defwpt"][0] == {"waypoints": waypoints}
        finally:
            second.disconnect()

    def test_connect_does_not_broadcast_shapes_to_other_clients(self, sio):
        """A client connecting must not re-send (or clear) shape data on
        every other connected client."""
        app, socketio, client = sio
        client.get_received()  # drain this client's own connect envelopes

        second = socketio.test_client(app)
        try:
            assert second.is_connected()
            events = [pkt["name"] for pkt in client.get_received()]
            assert "poly" not in events
            assert "polyline" not in events
        finally:
            second.disconnect()


class TestCommandEvent:
    def test_command_returns_result(self, sio):
        app, socketio, client = sio
        client.get_received()  # drain initial data
        client.emit("command", {"command": "CRE KL204"})
        received = client.get_received()
        results = [p for p in received if p["name"] == "command_result"]
        assert results
        assert results[0]["args"][0]["command"] == "CRE KL204"

    def test_failed_command_echoes_error_to_sender(self, sio):
        """A command that cannot be sent (no BlueSky client running) must
        produce user-visible feedback: an error echo to the sender. Nothing
        consumes the bare ``command_result``, and no BlueSky response will
        ever follow, so without the echo the command vanishes silently."""
        app, socketio, client = sio
        client.get_received()
        client.emit("command", {"command": "CRE KL204"})
        received = {p["name"]: p["args"][0] for p in client.get_received()}
        assert received["command_result"]["success"] is False
        echo = received["echo"]
        assert echo["flags"] == 1  # error
        assert "CRE KL204" in echo["text"]
        assert echo["sender"] is None  # WebATM-generated, not from a node

    def test_failed_command_echo_is_not_broadcast(self, sio):
        """The failure concerns only the client that sent the command; other
        browsers must not see an error echo for it."""
        app, socketio, client = sio
        client.get_received()
        second = socketio.test_client(app)
        try:
            second.get_received()  # drain connect envelopes
            client.emit("command", {"command": "CRE KL204"})
            assert "echo" not in {p["name"] for p in second.get_received()}
        finally:
            second.disconnect()

    def test_successful_command_does_not_echo(self, sio):
        """A command that was sent fine gets its feedback from BlueSky's own
        echo response; WebATM must not add one of its own."""
        app, socketio, client = sio
        client.get_received()
        app.bluesky_proxy.send_command = lambda command: True
        client.emit("command", {"command": "CRE KL204"})
        received = {p["name"]: p["args"][0] for p in client.get_received()}
        assert received["command_result"]["success"] is True
        assert "echo" not in received


class TestNodeEvents:
    def test_get_nodes_does_not_error(self, sio):
        app, socketio, client = sio
        client.get_received()
        # No clients tracked, but the handler should run without raising.
        client.emit("get_nodes")
        assert client.is_connected()

    def test_add_nodes_without_connection(self, sio):
        app, socketio, client = sio
        client.get_received()
        # addnodes raises RuntimeError (no client); the handler logs it.
        client.emit("add_nodes", {"count": 2})
        assert client.is_connected()

    def test_add_nodes_resolves_server_id_to_tracked_bytes(self, sio):
        """The frontend only ever has the serialized (hex/decoded) server ID
        strings, so the handler must map them back to the tracked server's
        original bytes — naively encoding the string would address a server
        that doesn't exist."""
        app, socketio, client = sio
        client.get_received()
        proxy = app.bluesky_proxy
        raw_server = b"S\x05z\x9d\x80"

        class RecordingClient:
            def __init__(self):
                self.calls = []

            def addnodes(self, count, server_id=None):
                self.calls.append((count, server_id))

        proxy.bluesky_client = RecordingClient()
        proxy.tracked_servers[raw_server] = {"server_id": raw_server}

        # Both serialized forms (id2str hex and safe_decode) must resolve.
        client.emit("add_nodes", {"count": 2, "server_id": raw_server.hex()})
        client.emit("add_nodes", {"count": 1, "server_id": raw_server.hex().upper()})
        assert proxy.bluesky_client.calls == [(2, raw_server), (1, raw_server)]

    def test_add_nodes_unknown_server_id_is_dropped(self, sio):
        """An unresolvable server ID must not be forwarded as garbage bytes."""
        app, socketio, client = sio
        client.get_received()
        proxy = app.bluesky_proxy

        class RecordingClient:
            def __init__(self):
                self.calls = []

            def addnodes(self, count, server_id=None):
                self.calls.append((count, server_id))

        proxy.bluesky_client = RecordingClient()

        client.emit("add_nodes", {"count": 2, "server_id": "deadbeef00"})
        assert proxy.bluesky_client.calls == []
        assert client.is_connected()

    def test_set_active_node_unknown_id(self, sio):
        app, socketio, client = sio
        client.get_received()
        client.emit("set_active_node", {"node_id": "deadbeef"})
        # Unknown node id is logged and ignored; connection stays up.
        assert client.is_connected()

    def test_set_active_node_without_network_client(self, sio):
        """A tracked node but no network client (disconnected) raises
        RuntimeError inside actnode; the handler must log it and carry on."""
        app, socketio, client = sio
        client.get_received()
        app.bluesky_proxy.tracked_nodes["abcd1234"] = {"node_id": b"\x01\x02"}
        client.emit("set_active_node", {"node_id": "abcd1234"})
        assert client.is_connected()

    def test_del_node_unknown_id(self, sio):
        app, socketio, client = sio
        client.get_received()
        client.emit("del_node", {"node_id": "deadbeef"})
        # Unknown node id is logged and ignored; connection stays up.
        assert client.is_connected()

    def test_del_node_without_network_client(self, sio):
        """A tracked node but no network client (disconnected) raises
        RuntimeError inside delnode; the handler must log it and carry on."""
        app, socketio, client = sio
        client.get_received()
        app.bluesky_proxy.tracked_nodes["abcd1234"] = {"node_id": b"\x01\x02"}
        client.emit("del_node", {"node_id": "abcd1234"})
        assert client.is_connected()

    def test_command_with_malformed_payload(self, sio):
        app, socketio, client = sio
        client.get_received()
        client.emit("command", None)
        received = client.get_received()
        results = [p for p in received if p["name"] == "command_result"]
        assert results and results[0]["args"][0]["success"] is False


class RecordingClient:
    """Network-client stand-in that records the node calls it receives."""

    def __init__(self):
        self.calls = []

    def addnodes(self, count, server_id=None):
        self.calls.append(("addnodes", count, server_id))

    def actnode(self, node_id):
        self.calls.append(("actnode", node_id))

    def delnode(self, node_id):
        self.calls.append(("delnode", node_id))


class TestMalformedPayloads:
    """Payloads come from the browser, so any JSON value can arrive."""

    @pytest.mark.parametrize("payload", ["ECHO hi", ["ECHO hi"], 7, True])
    def test_command_with_non_object_payload(self, sio, payload):
        app, socketio, client = sio
        client.get_received()
        client.emit("command", payload)
        results = [p for p in client.get_received() if p["name"] == "command_result"]
        assert results and results[0]["args"][0]["success"] is False

    @pytest.mark.parametrize("event", ["set_active_node", "del_node"])
    @pytest.mark.parametrize("payload", ["abcd1234", {"node_id": ["abcd1234"]}, 5])
    def test_node_event_with_malformed_node_id(self, sio, caplog, event, payload):
        app, socketio, client = sio
        proxy = app.bluesky_proxy
        proxy.bluesky_client = RecordingClient()
        proxy.tracked_nodes["abcd1234"] = {"node_id": b"\x01\x02"}
        client.emit(event, payload)
        assert proxy.bluesky_client.calls == []
        assert "Unhandled exception" not in caplog.text

    @pytest.mark.parametrize(
        "count", ["two", "2", 0, -1, 2.0, True, None, [1], 17, 10**6]
    )
    def test_add_nodes_rejects_invalid_count(self, sio, caplog, count):
        """BlueSky's server loop runs ``range(count)`` unguarded and spawns a
        process per node, so a bad count must never be forwarded."""
        app, socketio, client = sio
        proxy = app.bluesky_proxy
        proxy.bluesky_client = RecordingClient()
        client.emit("add_nodes", {"count": count})
        assert proxy.bluesky_client.calls == []
        assert "invalid count" in caplog.text

    def test_add_nodes_defaults_to_one_node(self, sio):
        app, socketio, client = sio
        proxy = app.bluesky_proxy
        proxy.bluesky_client = RecordingClient()
        client.emit("add_nodes", None)
        client.emit("add_nodes", {"count": 16, "server_id": ""})
        assert proxy.bluesky_client.calls == [
            ("addnodes", 1, None),
            ("addnodes", 16, None),
        ]

    def test_add_nodes_rejects_non_string_server_id(self, sio):
        app, socketio, client = sio
        proxy = app.bluesky_proxy
        proxy.bluesky_client = RecordingClient()
        client.emit("add_nodes", {"count": 1, "server_id": ["deadbeef00"]})
        assert proxy.bluesky_client.calls == []


class TestErrorLogging:
    def test_unexpected_handler_error_is_logged_with_traceback(self, sio, caplog):
        """Without the catch-all the traceback only reached stderr through
        the handler thread's excepthook, bypassing the WebATM log."""
        app, socketio, client = sio

        def boom():
            raise ValueError("kaboom")

        app.bluesky_proxy._emit_node_info = boom
        client.emit("get_nodes")

        records = [r for r in caplog.records if "get_nodes" in r.getMessage()]
        assert len(records) == 1
        assert records[0].levelname == "ERROR"
        assert records[0].exc_info[0] is ValueError
        assert client.is_connected()

    def test_node_request_while_disconnected_warns_without_traceback(self, sio, caplog):
        app, socketio, client = sio
        client.emit("add_nodes", {"count": 1})
        records = [r for r in caplog.records if "Cannot add nodes" in r.getMessage()]
        assert len(records) == 1
        assert records[0].levelname == "WARNING"
        assert records[0].exc_info is None
