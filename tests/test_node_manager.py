"""Tests for WebATM.proxy.managers.node_manager.NodeManager."""

import time

import pytest


class TestGetSafeActiveNode:
    def test_none_when_not_running(self, proxy, fake_client):
        proxy.bluesky_client = fake_client
        proxy.running = False
        assert proxy.node_mgr._get_safe_active_node() is None

    def test_none_when_no_tracked_nodes(self, proxy, fake_client):
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = b"\x01\x02\x03\x04\x81"
        assert proxy.node_mgr._get_safe_active_node() is None

    def test_returns_hex_when_active_node_tracked(self, proxy, fake_client):
        node_bytes = b"\x01\x02\x03\x04\x81"
        node_hex = node_bytes.hex()
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = node_bytes
        proxy.tracked_nodes[node_hex] = {"node_id": node_bytes}
        assert proxy.node_mgr._get_safe_active_node() == node_hex

    def test_none_when_act_id_not_tracked(self, proxy, fake_client):
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = b"\x09\x09\x09\x09\x81"
        proxy.tracked_nodes["deadbeef"] = {"node_id": b"x"}
        assert proxy.node_mgr._get_safe_active_node() is None


class TestServerTracking:
    def test_on_server_added(self, proxy):
        proxy.node_mgr._on_server_added(b"SRV01")
        assert b"SRV01" in proxy.tracked_servers

    def test_on_server_added_is_idempotent(self, proxy):
        proxy.node_mgr._on_server_added(b"SRV01")
        proxy.tracked_servers[b"SRV01"]["marker"] = True
        proxy.node_mgr._on_server_added(b"SRV01")
        # Existing entry not overwritten.
        assert proxy.tracked_servers[b"SRV01"].get("marker") is True

    def test_on_server_removed(self, proxy):
        proxy.tracked_servers[b"SRV01"] = {"server_id": b"SRV01"}
        proxy.node_mgr._on_server_removed(b"SRV01")
        assert b"SRV01" not in proxy.tracked_servers

    def test_on_server_removed_missing_is_noop(self, proxy):
        proxy.node_mgr._on_server_removed(b"GHOST")  # should not raise


class TestNodeAddedConnectionClock:
    """The first node appearing flips ``was_connected`` *and* restarts the
    data-flow timeout clock.

    Regression test for a demo-deploy disconnect: under a slow cold-start the
    node can take ~60s to spawn after ``start_client()``. ``_on_node_added``
    runs synchronously inside ``bluesky_client.update()`` and wins the race to
    set ``was_connected = True`` before the network timer can, so the timer's
    clock reset (guarded on ``not was_connected``) is skipped. If this handler
    doesn't reset the clock too, the stale ``start_client()`` timestamp is
    already older than ``connection_timeout`` and the connection is dropped the
    instant the node shows up.
    """

    def test_first_node_refreshes_last_successful_update(self, proxy, fake_client):
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = False
        # Clock as it would look after a slow cold start: further in the past
        # than connection_timeout allows.
        proxy.last_successful_update = time.time() - (proxy.connection_timeout + 60)

        before = time.time()
        proxy.node_mgr._on_node_added(b"\x01\x02\x03\x04\x81")

        assert proxy.was_connected is True
        # Clock restarted from "now" rather than left at the stale value.
        assert proxy.last_successful_update >= before
        # And the connection is no longer past the timeout window.
        assert time.time() - proxy.last_successful_update <= proxy.connection_timeout

    def test_clock_not_touched_when_already_connected(self, proxy, fake_client):
        # A second node arriving must not reset the clock — only the
        # False->True transition does, mirroring the network-timer guard.
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        proxy.tracked_nodes["aabbccdd81"] = {"node_id": b"\xaa\xbb\xcc\xdd\x81"}
        sentinel = time.time() - 5
        proxy.last_successful_update = sentinel

        proxy.node_mgr._on_node_added(b"\x01\x02\x03\x04\x81")

        assert proxy.last_successful_update == sentinel


class TestUsesPersistentManagers:
    """The node manager must reuse the proxy's persistent manager instances
    (``data_mgr``, ``connection_mgr``) rather than constructing throwaway
    ones, so monkeypatching them takes effect and no redundant objects are
    created."""

    def test_first_node_emits_via_proxy_data_mgr(self, proxy, fake_client, monkeypatch):
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = False
        statuses = []
        monkeypatch.setattr(
            proxy.data_mgr,
            "_emit_connection_status",
            lambda connected: statuses.append(connected),
        )
        proxy.node_mgr._on_node_added(b"\x01\x02\x03\x04\x81")
        assert statuses == [True]

    def test_check_node_shutdown_uses_proxy_connection_mgr(self, proxy, monkeypatch):
        proxy.running = True
        proxy.was_connected = True
        proxy.tracked_nodes.clear()
        reasons = []
        monkeypatch.setattr(
            proxy.connection_mgr,
            "_handle_disconnection",
            lambda reason: reasons.append(reason),
        )
        proxy.node_mgr._check_node_shutdown()
        assert reasons == ["All nodes removed (server shutdown)"]


class TestReactivateOnNodeAdded:
    """A node discovered while the client's active node is dead must become
    the new active node.

    Regression test: the network client auto-selects only the very first node
    it ever sees, and removal-failover needs a survivor. When the last node
    vanishes (e.g. its process crashes) and a node is added afterwards,
    ``act_id`` kept pointing at the dead node, the actonly subscriptions
    (ACDATA/ROUTEDATA) never moved to the new node, and the data-flow timeout
    tore down a live connection ~10s later."""

    def test_node_added_with_stale_act_id_reactivates(self, proxy, fake_client):
        dead_bytes = b"\x01\x02\x03\x04\x81"
        new_bytes = b"\x01\x02\x03\x04\x82"
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = dead_bytes  # removed node; not in client.nodes
        fake_client.nodes = {new_bytes}

        proxy.node_mgr._on_node_added(new_bytes)

        assert fake_client.act_id == new_bytes

    def test_node_added_with_live_act_id_keeps_it(self, proxy, fake_client):
        active_bytes = b"\x01\x02\x03\x04\x81"
        new_bytes = b"\x01\x02\x03\x04\x82"
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        proxy.tracked_nodes[active_bytes.hex()] = {"node_id": active_bytes}
        fake_client.act_id = active_bytes
        fake_client.nodes = {active_bytes, new_bytes}

        proxy.node_mgr._on_node_added(new_bytes)

        assert fake_client.act_id == active_bytes


class TestNodeRemoval:
    def test_on_node_removed_deletes_tracked_node(self, proxy):
        node_bytes = b"\x01\x02\x03\x04\x81"
        node_hex = node_bytes.hex()
        proxy.tracked_nodes[node_hex] = {"node_id": node_bytes}
        proxy.node_mgr._on_node_removed(node_bytes)
        assert node_hex not in proxy.tracked_nodes

    def test_on_node_removed_unknown_is_noop(self, proxy):
        proxy.node_mgr._on_node_removed(b"\xaa\xbb\xcc\xdd\x81")  # should not raise

    def test_removing_active_node_fails_over_to_survivor(self, proxy, fake_client):
        """Deleting the active node (e.g. via DELNODE) must re-activate a
        surviving node, or the client stays subscribed to a dead node and the
        UI reads as disconnected while the server is alive."""
        active_bytes = b"\x01\x02\x03\x04\x81"
        survivor_bytes = b"\x01\x02\x03\x04\x82"
        proxy.bluesky_client = fake_client
        fake_client.act_id = active_bytes
        proxy.tracked_nodes[active_bytes.hex()] = {"node_id": active_bytes}
        proxy.tracked_nodes[survivor_bytes.hex()] = {"node_id": survivor_bytes}

        proxy.node_mgr._on_node_removed(active_bytes)

        assert fake_client.act_id == survivor_bytes

    def test_removal_drops_the_node_cached_shapes(self, proxy):
        """A removed node's IDs are never reused, so its cached shapes can
        never be served again and must not linger in the per-node caches."""
        node_bytes = b"\x01\x02\x03\x04\x81"
        node_hex = node_bytes.hex()
        proxy.tracked_nodes[node_hex] = {"node_id": node_bytes}
        proxy.poly_data_by_node[node_hex] = {"polys": {"AREA1": {"name": "AREA1"}}}
        proxy.polyline_data_by_node[node_hex] = {"polys": {"LINE1": {"name": "LINE1"}}}

        proxy.node_mgr._on_node_removed(node_bytes)

        assert node_hex not in proxy.poly_data_by_node
        assert node_hex not in proxy.polyline_data_by_node

    def test_last_node_removed_schedules_daemon_shutdown_check(
        self, proxy, monkeypatch
    ):
        """The 1 s shutdown re-check timer must be a daemon like every other
        timer, so a pending check cannot block interpreter exit."""
        import threading

        created = []

        class FakeTimer:
            def __init__(self, interval, function):
                self.interval = interval
                self.function = function
                self.daemon = False
                self.started = False
                created.append(self)

            def start(self):
                self.started = True

        monkeypatch.setattr(threading, "Timer", FakeTimer)

        node_bytes = b"\x01\x02\x03\x04\x81"
        proxy.running = True
        proxy.was_connected = True
        proxy.tracked_nodes[node_bytes.hex()] = {"node_id": node_bytes}

        proxy.node_mgr._on_node_removed(node_bytes)

        assert len(created) == 1
        timer = created[0]
        assert timer.interval == 1.0
        assert timer.function == proxy.node_mgr._check_node_shutdown
        assert timer.daemon is True
        assert timer.started is True

    def test_removing_inactive_node_keeps_active_node(self, proxy, fake_client):
        active_bytes = b"\x01\x02\x03\x04\x81"
        other_bytes = b"\x01\x02\x03\x04\x82"
        proxy.bluesky_client = fake_client
        fake_client.act_id = active_bytes
        proxy.tracked_nodes[active_bytes.hex()] = {"node_id": active_bytes}
        proxy.tracked_nodes[other_bytes.hex()] = {"node_id": other_bytes}

        proxy.node_mgr._on_node_removed(other_bytes)

        assert fake_client.act_id == active_bytes


class TestEmitNodeInfo:
    def test_emits_node_info_payload(self, proxy, fake_socketio):
        node_bytes = b"\x01\x02\x03\x04\x81"
        node_hex = node_bytes.hex()
        proxy.tracked_nodes[node_hex] = {
            "node_id": node_bytes,
            "node_id_str": node_hex,
            "node_num": 1,
            "server_id": b"SRV\x80\x80",
            "status": "init",
            "time": "00:00:00",
        }
        proxy.tracked_servers[b"SRV\x80\x80"] = {"server_id": b"SRV\x80\x80"}

        proxy.node_mgr._emit_node_info()

        payload = fake_socketio.last("node_info")
        assert payload is not None
        assert payload["total_nodes"] == 1
        assert node_hex in payload["nodes"]
        # server_id should be decoded and carry the hex variant; the old
        # server_id_raw field (a Python bytes repr) is gone.
        node_entry = payload["nodes"][node_hex]
        assert "server_id_hex" in node_entry
        assert "server_id_raw" not in node_entry

    def test_no_emit_without_clients(self, proxy, fake_socketio):
        proxy.connected_clients = 0
        proxy.node_mgr._emit_node_info()
        assert fake_socketio.count("node_info") == 0


class TestEmitActiveNodePolyData:
    """Shape (re-)emission when the active node changes."""

    def _make_active(self, proxy, fake_client, node_bytes=b"\x01\x02\x03\x04\x81"):
        node_hex = node_bytes.hex()
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = node_bytes
        proxy.tracked_nodes[node_hex] = {"node_id": node_bytes}
        return node_hex

    def test_emits_stored_shapes_of_active_node(
        self, proxy, fake_client, fake_socketio
    ):
        node_hex = self._make_active(proxy, fake_client)
        stored = {"polys": {"AREA1": {"name": "AREA1", "lat": [52.0], "lon": [4.0]}}}
        proxy.poly_data_by_node[node_hex] = stored

        proxy.node_mgr._emit_active_node_poly_data()

        assert fake_socketio.last("poly") == stored
        # No polylines stored for the node -> cleared with the empty set.
        assert fake_socketio.last("polyline") == {"polys": {}}

    def test_clears_with_authoritative_empty_set_when_node_has_no_shapes(
        self, proxy, fake_client, fake_socketio
    ):
        """Regression: switching to a node without shapes must emit
        ``{"polys": {}}``. The frontend parses a bare ``{}`` as a legacy
        single-shape payload and ignores it, so the previous node's shapes
        would stay on the map."""
        other_hex = "aabbccdd81"
        proxy.poly_data_by_node[other_hex] = {"polys": {"OLD": {"name": "OLD"}}}
        self._make_active(proxy, fake_client)

        proxy.node_mgr._emit_active_node_poly_data()

        assert fake_socketio.last("poly") == {"polys": {}}
        assert fake_socketio.last("polyline") == {"polys": {}}

    def test_clears_when_no_active_node(self, proxy, fake_client, fake_socketio):
        proxy.bluesky_client = fake_client
        proxy.running = True

        proxy.node_mgr._emit_active_node_poly_data()

        assert fake_socketio.last("poly") == {"polys": {}}
        assert fake_socketio.last("polyline") == {"polys": {}}

    def test_no_emit_without_clients(self, proxy, fake_client, fake_socketio):
        self._make_active(proxy, fake_client)
        proxy.connected_clients = 0

        proxy.node_mgr._emit_active_node_poly_data()

        assert fake_socketio.count("poly") == 0
        assert fake_socketio.count("polyline") == 0


class TestActnodeChangedTrafficClear:
    """Switching the active node drops the previous node's cached aircraft
    and sim info: the caches would otherwise be re-served (initial_data
    snapshot, backup emit) until the new node's streams produce their first
    frames — e.g. the header keeps showing the old node's clock and
    scenario on a node that is sitting at 00:00:00."""

    def test_switch_clears_cached_traffic_and_emits_empty_acdata(
        self, proxy, fake_client, fake_socketio
    ):
        from WebATM.utils import empty_traffic_data

        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.traffic_data = {"id": ["OLDNODE1"], "lat": [1.0]}

        proxy.node_mgr._on_actnode_changed(b"\x01\x02\x03\x04\x81")

        assert proxy.traffic_data == empty_traffic_data()
        assert fake_socketio.last("acdata") == empty_traffic_data()

    def test_switch_emits_cleared_siminfo_to_browsers(
        self, proxy, fake_client, fake_socketio
    ):
        """Regression: only acdata was cleared in browsers on a node switch,
        so the header kept the previous node's clock/speed/run-state (and its
        play/pause button) until the new node's next 1 Hz SIMINFO tick."""
        from WebATM.utils import empty_sim_data

        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.sim_data = {"simt": 6169.0, "scenname": "OLD", "state": 2}

        proxy.node_mgr._on_actnode_changed(b"\x01\x02\x03\x04\x81")

        assert fake_socketio.last("siminfo") == empty_sim_data()

    def test_switch_clears_cached_sim_info(self, proxy, fake_client):
        """Regression: the previous node's SIMINFO cache survived a node
        switch, so the 0.5 s backup emit and the initial_data snapshot kept
        serving the old node's clock/scenario/aircraft count as if they
        belonged to the newly active node."""
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.sim_data = {"simt": 6169.0, "scenname": "OLD", "ntraf": 3}

        proxy.node_mgr._on_actnode_changed(b"\x01\x02\x03\x04\x81")

        assert proxy.sim_data == {}

    def test_switch_clears_cache_even_without_clients(
        self, proxy, fake_client, fake_socketio
    ):
        from WebATM.utils import empty_traffic_data

        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.connected_clients = 0
        proxy.traffic_data = {"id": ["OLDNODE1"], "lat": [1.0]}

        proxy.node_mgr._on_actnode_changed(b"\x01\x02\x03\x04\x81")

        assert proxy.traffic_data == empty_traffic_data()
        assert fake_socketio.count("acdata") == 0
        assert fake_socketio.count("siminfo") == 0

    def test_not_running_is_a_noop(self, proxy, fake_client, fake_socketio):
        proxy.bluesky_client = fake_client
        proxy.running = False
        proxy.traffic_data = {"id": ["KEEP"], "lat": [1.0]}

        proxy.node_mgr._on_actnode_changed(b"\x01\x02\x03\x04\x81")

        assert proxy.traffic_data == {"id": ["KEEP"], "lat": [1.0]}
        assert fake_socketio.count("acdata") == 0

    def test_switch_requests_new_active_nodes_cmddict(self, proxy, fake_client):
        """STACKCMDS is per-node state that only the active node's answer may
        update, so a switch must re-request it from the new node — otherwise
        the console keeps validating against the previous node's commands."""
        proxy.bluesky_client = fake_client
        proxy.running = True
        new_active = b"\x01\x02\x03\x04\x81"

        proxy.node_mgr._on_actnode_changed(new_active)

        assert ("REQUEST", ["STACKCMDS"], new_active) in fake_client.sent


class TestDelegationToNetworkClient:
    def test_actnode_raises_without_client(self, proxy):
        proxy.bluesky_client = None
        with pytest.raises(RuntimeError):
            proxy.node_mgr.actnode(b"node")

    def test_actnode_delegates(self, proxy, fake_client):
        proxy.bluesky_client = fake_client
        proxy.node_mgr.actnode(b"node")
        assert fake_client.act_id == b"node"

    def test_addnodes_raises_without_client(self, proxy):
        proxy.bluesky_client = None
        with pytest.raises(RuntimeError):
            proxy.node_mgr.addnodes(2)

    def test_addnodes_delegates(self, proxy, fake_client):
        proxy.bluesky_client = fake_client
        proxy.node_mgr.addnodes(3, server_id=b"SRV")
        assert ("ADDNODES", {"count": 3}, b"SRV") in fake_client.sent

    def test_delnode_raises_without_client(self, proxy):
        proxy.bluesky_client = None
        with pytest.raises(RuntimeError):
            proxy.node_mgr.delnode(b"node")

    def test_delnode_delegates(self, proxy, fake_client):
        proxy.bluesky_client = fake_client
        proxy.node_mgr.delnode(b"node")
        assert ("DELNODE", b"node", None) in fake_client.sent


class TestCustomWaypointsFollowTheActiveNode:
    def test_switch_emits_new_active_nodes_waypoints(
        self, proxy, fake_client, fake_socketio
    ):
        node_a, node_b = b"\x01\x02\x03\x04\x81", b"\x01\x02\x03\x04\x82"
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        for node in (node_a, node_b):
            proxy.tracked_nodes[node.hex()] = {"node_id": node}
        proxy.custom_wpts_by_node[node_a.hex()] = [
            {"name": "ALPHA", "lat": 52.0, "lon": 4.0}
        ]

        fake_client.act_id = node_b
        proxy.node_mgr._on_actnode_changed(node_b)
        assert fake_socketio.last("defwpt") == {"waypoints": []}

        fake_client.act_id = node_a
        proxy.node_mgr._on_actnode_changed(node_a)
        assert fake_socketio.last("defwpt") == {
            "waypoints": [{"name": "ALPHA", "lat": 52.0, "lon": 4.0}]
        }

    def test_removed_node_forgets_its_waypoints(self, proxy, fake_client):
        node = b"\x01\x02\x03\x04\x81"
        proxy.bluesky_client = fake_client
        proxy.tracked_nodes[node.hex()] = {"node_id": node}
        proxy.custom_wpts_by_node[node.hex()] = [
            {"name": "ALPHA", "lat": 52.0, "lon": 4.0}
        ]

        proxy.node_mgr._on_node_removed(node)

        assert proxy.custom_wpts_by_node == {}
