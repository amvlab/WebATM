"""Tests for the proxy event handlers (WebATM.proxy.handlers.*).

These handlers fetch the process-global proxy via ``get_bluesky_proxy()``; the
``proxy`` fixture registers a real proxy (wired to a fake Socket.IO) as that
global, so the handlers operate against it directly.
"""

import logging
import time

import pytest

from WebATM.proxy import set_bluesky_proxy
from WebATM.proxy.handlers.commands import (
    on_stack_received,
    on_stackcmds_received,
)
from WebATM.proxy.handlers.echo import echo
from WebATM.proxy.handlers.events import on_request_received, on_reset_received
from WebATM.proxy.handlers.navigation import on_defwpt_received
from WebATM.proxy.handlers.routes import on_routedata_received
from WebATM.proxy.handlers.shapes import (
    _separate_poly_and_polyline_data,
    on_poly_received,
)
from WebATM.proxy.handlers.simulation import on_acdata_received, on_siminfo_received
from WebATM.proxy.handlers.visualization import (
    on_plot_received,
    on_showdialog_received,
    on_simsettings_received,
    on_trails_received,
)


class TestSiminfoHandler:
    def test_stores_sim_data(self, proxy, fake_socketio):
        on_siminfo_received(
            1.0, 0.05, 12.0, "2024-01-01", 3, 1, "demo", sender_id=b"\x01\x02"
        )
        assert proxy.sim_data["speed"] == 1.0
        assert proxy.sim_data["ntraf"] == 3
        assert proxy.sim_data["scenname"] == "demo"
        assert proxy.sim_data["sender_id"] == b"\x01\x02".hex()

    def test_emits_siminfo(self, proxy, fake_socketio):
        on_siminfo_received(1.0, 0.05, 12.0, "utc", 3, 1, "demo", sender_id=b"\x01")
        assert fake_socketio.count("siminfo") == 1

    def test_ignored_when_reconnection_disallowed(self, proxy, fake_socketio):
        proxy.allow_reconnection = False
        on_siminfo_received(1.0, 0.05, 12.0, "utc", 3, 1, "demo", sender_id=b"\x01")
        assert proxy.sim_data == {}
        assert fake_socketio.count("siminfo") == 0

    def test_handles_none_values(self, proxy):
        on_siminfo_received(None, None, None, None, None, None, None, sender_id=b"\x01")
        assert proxy.sim_data["speed"] == 0.0
        assert proxy.sim_data["ntraf"] == 0
        assert proxy.sim_data["scenname"] == ""

    def test_updates_tracked_node_status(self, proxy, fake_socketio):
        sender = b"\x01\x02"
        proxy.tracked_nodes[sender.hex()] = {"status": "init", "time": "00:00:00"}
        on_siminfo_received(1.0, 0.05, 0.0, "utc", 2, 1, "RUNNING", sender_id=sender)
        assert proxy.tracked_nodes[sender.hex()]["status"] == "RUNNING"

    def test_tracked_node_clock_does_not_wrap_after_a_day(self, proxy, fake_socketio):
        # The node card must match the header clock, which never wraps.
        sender = b"\x01\x02"
        proxy.tracked_nodes[sender.hex()] = {"status": "init", "time": "00:00:00"}
        on_siminfo_received(1.0, 0.05, 90020.0, "utc", 2, 1, "demo", sender_id=sender)
        assert proxy.tracked_nodes[sender.hex()]["time"] == "25:00:20"

    def test_no_proxy_is_safe(self, fake_socketio):
        set_bluesky_proxy(None)
        # Should simply return without raising.
        on_siminfo_received(1.0, 0.0, 0.0, "utc", 0, 0, "x", sender_id=b"\x01")

    def test_missing_sender_id_is_handled(self, proxy, fake_socketio):
        # Regression: the old fallback imported the bluesky package (not a
        # dependency of standalone WebATM) when sender_id was missing.
        on_siminfo_received(1.0, 0.05, 12.0, "utc", 3, 1, "demo")
        assert proxy.sim_data["sender_id"] is None
        assert fake_socketio.count("siminfo") == 1


class TestSiminfoActiveNodeFiltering:
    """The header clock/rate/state must follow the ACTIVE node only (multi-node
    fix #67): on_siminfo_received caches and emits sim data solely for the active
    node, while still updating per-node tracking for every node."""

    def _activate(self, proxy, fake_client, active_bytes):
        """Wire the proxy so _get_safe_active_node() resolves to active_bytes."""
        active_hex = active_bytes.hex()
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = active_bytes
        proxy.tracked_nodes[active_hex] = {"status": "init", "time": "00:00:00"}
        return active_hex

    def test_active_node_updates_header_sim_data(
        self, proxy, fake_client, fake_socketio
    ):
        active = b"\xaa\xaa\xaa\xaa\x81"
        active_hex = self._activate(proxy, fake_client, active)
        on_siminfo_received(1.0, 0.05, 12.0, "utc", 3, 1, "demo", sender_id=active)
        assert proxy.sim_data["scenname"] == "demo"
        assert proxy.sim_data["sender_id"] == active_hex
        assert fake_socketio.count("siminfo") == 1

    def test_non_active_node_does_not_touch_header(
        self, proxy, fake_client, fake_socketio
    ):
        active = b"\xaa\xaa\xaa\xaa\x81"
        self._activate(proxy, fake_client, active)
        proxy.sim_data = {"scenname": "ACTIVE"}  # sentinel set by the active node
        other = b"\xbb\xbb\xbb\xbb\x81"
        proxy.tracked_nodes[other.hex()] = {"status": "init", "time": "00:00:00"}

        on_siminfo_received(2.0, 0.05, 99.0, "utc", 7, 1, "other", sender_id=other)

        # Header sim data is left untouched and nothing is emitted...
        assert proxy.sim_data == {"scenname": "ACTIVE"}
        assert fake_socketio.count("siminfo") == 0
        # ...but the non-active node's own clock/status is still tracked.
        assert proxy.tracked_nodes[other.hex()]["status"] == "other"

    def test_falls_back_to_any_sender_without_active_node(self, proxy, fake_socketio):
        # No client/active node resolvable yet -> single-node display still works.
        on_siminfo_received(1.0, 0.05, 5.0, "utc", 1, 1, "solo", sender_id=b"\x01\x02")
        assert proxy.sim_data["scenname"] == "solo"
        assert fake_socketio.count("siminfo") == 1


class TestSiminfoNodeInfoThrottle:
    """The Simulation Nodes panel is refreshed on a wall-clock cadence
    (``node_info_interval``), not on a sim-time modulo. A sim-time throttle
    spams while paused on a multiple, never fires while paused off-multiple, and
    skips refreshes when fast-forwarding past the multiple."""

    def _track(self, proxy, sender=b"\x01\x02"):
        proxy.tracked_nodes[sender.hex()] = {"status": "init", "time": "00:00:00"}
        return sender

    def test_refreshes_when_interval_elapsed(self, proxy, fake_socketio):
        sender = self._track(proxy)
        proxy.last_node_info_emit = 0  # long ago -> interval has elapsed
        # simt=3.0 is NOT a multiple of 5; the old throttle would stay silent.
        on_siminfo_received(1.0, 0.05, 3.0, "utc", 1, 1, "run", sender_id=sender)
        assert fake_socketio.count("node_info") == 1

    def test_suppressed_within_interval(self, proxy, fake_socketio):
        sender = self._track(proxy)
        proxy.node_info_interval = 1.0
        proxy.last_node_info_emit = time.time()  # just emitted
        # simt=5.0 IS a multiple of 5; the old throttle would have spammed here.
        on_siminfo_received(1.0, 0.05, 5.0, "utc", 1, 1, "run", sender_id=sender)
        assert fake_socketio.count("node_info") == 0

    def test_emit_advances_timestamp(self, proxy, fake_socketio):
        sender = self._track(proxy)
        proxy.last_node_info_emit = 0
        before = time.time()
        on_siminfo_received(1.0, 0.05, 7.0, "utc", 1, 1, "run", sender_id=sender)
        assert fake_socketio.count("node_info") == 1
        assert proxy.last_node_info_emit >= before


class TestAcdataHandler:
    def test_stores_and_emits_traffic_data(self, proxy, fake_socketio):
        data = {"id": ["AC1", "AC2"], "lat": [1.0, 2.0]}
        on_acdata_received(data)
        assert proxy.traffic_data["id"] == ["AC1", "AC2"]
        assert fake_socketio.count("acdata") == 1

    def test_ignored_when_reconnection_disallowed(self, proxy, fake_socketio):
        proxy.allow_reconnection = False
        on_acdata_received({"id": ["AC1"]})
        assert proxy.traffic_data == {}

    def test_wire_action_does_not_clear_aircraft(self, proxy, fake_client):
        # Reset clearing is the RESET topic's job (on_reset_received); a
        # shared-state action on the ACDATA context must not wipe traffic.
        proxy.bluesky_client = fake_client
        fake_client.context.action = "R"
        on_acdata_received({"id": ["AC1"]})
        assert proxy.traffic_data["id"] == ["AC1"]


class TestAcdataActiveNodeFiltering:
    """Traffic is displayed for the ACTIVE node only: on_acdata_received caches
    and emits the active node's aircraft and skips frames from background nodes
    *before* serializing them, mirroring the SIMINFO active-node filter."""

    def _activate(self, proxy, fake_client, active_bytes):
        """Wire the proxy so _get_safe_active_node() resolves to active_bytes."""
        active_hex = active_bytes.hex()
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = active_bytes
        proxy.tracked_nodes[active_hex] = {"status": "init", "time": "00:00:00"}
        return active_hex

    def test_active_node_traffic_is_stored_and_emitted(
        self, proxy, fake_client, fake_socketio
    ):
        active = b"\xaa\xaa\xaa\xaa\x81"
        self._activate(proxy, fake_client, active)
        fake_client.context.sender_id = active

        on_acdata_received({"id": ["AC1", "AC2"]})

        assert proxy.traffic_data["id"] == ["AC1", "AC2"]
        assert fake_socketio.count("acdata") == 1

    def test_non_active_node_traffic_is_dropped(
        self, proxy, fake_client, fake_socketio
    ):
        active = b"\xaa\xaa\xaa\xaa\x81"
        self._activate(proxy, fake_client, active)
        other = b"\xbb\xbb\xbb\xbb\x81"
        proxy.tracked_nodes[other.hex()] = {"status": "init", "time": "00:00:00"}
        fake_client.context.sender_id = other

        on_acdata_received({"id": ["GHOST"]})

        # A background node's traffic is neither cached nor emitted.
        assert proxy.traffic_data == {}
        assert fake_socketio.count("acdata") == 0

    def test_non_active_node_still_counts_as_liveness(self, proxy, fake_client):
        active = b"\xaa\xaa\xaa\xaa\x81"
        self._activate(proxy, fake_client, active)
        other = b"\xbb\xbb\xbb\xbb\x81"
        proxy.tracked_nodes[other.hex()] = {"status": "init", "time": "00:00:00"}
        fake_client.context.sender_id = other
        proxy.last_successful_update = 0.0

        on_acdata_received({"id": ["GHOST"]})

        # Filtered for display, but receiving it still proves the link is alive.
        assert proxy.last_successful_update > 0.0

    def test_falls_back_to_any_sender_without_active_node(self, proxy, fake_socketio):
        # No client / active node resolvable yet -> single-node display works.
        on_acdata_received({"id": ["SOLO"]})
        assert proxy.traffic_data["id"] == ["SOLO"]
        assert fake_socketio.count("acdata") == 1

    def test_client_without_context_is_accepted(self, proxy, fake_socketio):
        # A client that exposes no shared context (e.g. mid-construction)
        # must not crash sender resolution; the frame falls back to accepted.
        proxy.bluesky_client = object()
        on_acdata_received({"id": ["AC1"]})
        assert proxy.traffic_data["id"] == ["AC1"]
        assert fake_socketio.count("acdata") == 1


class TestAcdataThrottle:
    """Serializing + emitting only happen when an emit is actually due
    (acdata_interval); rapid frames within the window are skipped wholesale."""

    def test_second_frame_within_interval_is_not_re_emitted(self, proxy, fake_socketio):
        on_acdata_received({"id": ["AC1"]})
        assert fake_socketio.count("acdata") == 1
        cached = proxy.traffic_data

        # A second frame immediately after (well within acdata_interval) is not
        # re-emitted, and the cached frame is left untouched (not re-serialized).
        on_acdata_received({"id": ["AC2"]})
        assert fake_socketio.count("acdata") == 1
        assert proxy.traffic_data is cached
        assert proxy.traffic_data["id"] == ["AC1"]


class TestAcdataCachingWithoutClients:
    """The traffic cache must track the live feed even with no browser
    attached: the initial_data snapshot, the 0.5 s backup timer and the
    ROUTEDATA aircraft filter all serve ``proxy.traffic_data`` verbatim, so a
    cache frozen while unwatched hands the next client the aircraft from the
    moment the last one left — ghosts at stale positions, resurrected deleted
    aircraft, and route frames filtered against a stale id list."""

    def test_frame_is_cached_but_not_emitted_without_clients(
        self, proxy, fake_socketio
    ):
        proxy.connected_clients = 0
        on_acdata_received({"id": ["AC1"], "lat": [1.0]})
        assert proxy.traffic_data["id"] == ["AC1"]
        assert fake_socketio.count("acdata") == 0

    def test_deletions_while_unwatched_reach_the_cache(self, proxy, fake_socketio):
        # A client watches two aircraft, then leaves...
        on_acdata_received({"id": ["AC1", "AC2"]})
        assert proxy.traffic_data["id"] == ["AC1", "AC2"]

        # ...AC2 is deleted while nobody is connected: the next frame must
        # replace the cached pair, not be dropped at the client gate.
        proxy.connected_clients = 0
        proxy.last_acdata_emit = 0  # throttle interval elapsed
        on_acdata_received({"id": ["AC1"]})
        assert proxy.traffic_data["id"] == ["AC1"]
        assert fake_socketio.count("acdata") == 1  # only the first frame

    def test_cache_refresh_is_still_throttled(self, proxy, fake_socketio):
        proxy.connected_clients = 0
        on_acdata_received({"id": ["AC1"]})
        cached = proxy.traffic_data
        # A second frame within acdata_interval is skipped wholesale.
        on_acdata_received({"id": ["AC2"]})
        assert proxy.traffic_data is cached


class TestEchoHandler:
    def test_emits_echo_with_hex_sender(self, proxy, fake_socketio):
        echo("hello world", flags=1, sender_id=b"NODE1")
        payload = fake_socketio.last("echo")
        assert payload["text"] == "hello world"
        assert payload["flags"] == 1
        # Same hex form as node_info payloads and the nodes panel.
        assert payload["sender"] == b"NODE1".hex()
        assert fake_socketio.count("echo") == 1

    def test_bluesky_error_bitmask_maps_to_error_level(self, proxy, fake_socketio):
        # BS_ARGERR=1, BS_FUNERR=2, BS_CMDERR=4: all mark failed commands, so
        # each must render as an error (1), never warning (2) or info (0).
        for bs_flags in (1, 2, 4):
            echo("command failed", flags=bs_flags)
            assert fake_socketio.last("echo")["flags"] == 1

    def test_ok_flags_stay_info(self, proxy, fake_socketio):
        echo("all good", flags=0)
        assert fake_socketio.last("echo")["flags"] == 0

    def test_none_text_becomes_empty_string(self, proxy, fake_socketio):
        echo(None)
        assert fake_socketio.last("echo")["text"] == ""

    def test_ignored_when_reconnection_disallowed(self, proxy, fake_socketio):
        proxy.allow_reconnection = False
        echo("test")
        assert fake_socketio.count("echo") == 0


class TestStackcmdsHandler:
    def _activate(self, proxy, fake_client, active_bytes):
        """Wire the proxy so _get_safe_active_node() resolves to active_bytes."""
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = active_bytes
        proxy.tracked_nodes[active_bytes.hex()] = {"status": "init", "time": "00:00:00"}

    def test_updates_cmddict_and_emits(self, proxy, fake_socketio):
        on_stackcmds_received({"cmddict": {"CRE": "acid,type"}})
        assert proxy.cmddict["CRE"] == "acid,type"
        assert fake_socketio.count("cmddict") == 1

    def test_replace_action_drops_stale_commands(
        self, proxy, fake_client, fake_socketio
    ):
        """BlueSky answers STACKCMDS REQUESTs with a full Replace of the
        node's command set; merging instead left commands that no longer
        exist on the node (e.g. from a previously active node's plugin) in
        the console's autocomplete/validation dictionary forever."""
        active = b"\xaa\xaa\xaa\xaa\x81"
        self._activate(proxy, fake_client, active)
        proxy.cmddict["PASSENGERS"] = "acid,[count]"

        fake_client.context.action = b"R"
        fake_client.context.sender_id = active
        on_stackcmds_received({"cmddict": {"CRE": "acid,type"}})

        assert proxy.cmddict == {"CRE": "acid,type"}
        assert fake_socketio.last("cmddict") == {"cmddict": {"CRE": "acid,type"}}

    def test_background_node_answer_is_ignored(self, proxy, fake_client, fake_socketio):
        """The node-added REQUEST is a broadcast, so every node answers with
        its own command set; only the active node's answer may win — the
        console sends commands to the active node."""
        active = b"\xaa\xaa\xaa\xaa\x81"
        other = b"\xbb\xbb\xbb\xbb\x82"
        self._activate(proxy, fake_client, active)
        proxy.cmddict["PASSENGERS"] = "acid,[count]"

        fake_client.context.action = b"R"
        fake_client.context.sender_id = other
        on_stackcmds_received({"cmddict": {"CRE": "acid,type"}})

        assert "CRE" not in proxy.cmddict
        assert proxy.cmddict["PASSENGERS"] == "acid,[count]"
        assert fake_socketio.count("cmddict") == 0

    def test_accepted_when_active_node_unresolved(self, proxy, fake_client):
        """Same fallback as SIMINFO/ACDATA: with no resolvable active node
        (early in connection setup) the answer is accepted so a single-node
        display still works."""
        proxy.bluesky_client = fake_client
        fake_client.context.action = b"R"
        fake_client.context.sender_id = b"\xaa\xaa\xaa\xaa\x81"
        on_stackcmds_received({"cmddict": {"CRE": "acid,type"}})
        assert proxy.cmddict == {"CRE": "acid,type"}

    def test_non_dict_data_does_not_raise(self, proxy):
        on_stackcmds_received("some string")
        on_stackcmds_received(b"bytes")

    def test_dict_without_cmddict_key_does_not_raise(self, proxy, fake_socketio):
        on_stackcmds_received({"other": 1})
        assert fake_socketio.count("cmddict") == 0

    def test_ignored_when_reconnection_disallowed(self, proxy, fake_socketio):
        proxy.allow_reconnection = False
        proxy.last_successful_update = 42.0
        on_stackcmds_received({"cmddict": {"CRE": "acid,type"}})
        assert "CRE" not in proxy.cmddict
        assert fake_socketio.count("cmddict") == 0
        assert proxy.last_successful_update == 42.0  # liveness untouched


class TestStackReceivedHandler:
    def test_forwarded_command_emitted_to_browsers(self, proxy, fake_socketio):
        # A scenario-file GUI command (e.g. PAN) forwarded by the simulation
        # goes to browsers as stack_command; the frontend CommandHandler
        # executes it (or reports it unsupported) exactly like typed input.
        on_stack_received("PAN EHAM")
        assert fake_socketio.count("stack_command") == 1
        payload = fake_socketio.last("stack_command")
        assert payload["command"] == "PAN EHAM"
        assert "timestamp" in payload

    def test_semicolon_joined_payload_is_split(self, proxy, fake_socketio):
        # BlueSky's stack.forward() joins multiple commands with ';' and its
        # reference client splits them back apart; mirror that.
        on_stack_received("PAN EHAM; ZOOM 2")
        assert fake_socketio.count("stack_command") == 2
        first, second = fake_socketio.events("stack_command")
        assert first["command"] == "PAN EHAM"
        assert second["command"] == "ZOOM 2"

    def test_list_of_commands(self, proxy, fake_socketio):
        on_stack_received(["PAN EHAM", "ZOOM 0.4"])
        assert fake_socketio.count("stack_command") == 2

    def test_empty_command_skipped(self, proxy, fake_socketio):
        on_stack_received(["", "   ", " ; "])
        assert fake_socketio.count("stack_command") == 0

    def test_non_string_entries_skipped(self, proxy, fake_socketio):
        on_stack_received(["PAN EHAM", 42, None])
        assert fake_socketio.count("stack_command") == 1

    def test_dropped_without_connected_browsers(self, proxy, fake_socketio):
        # No browser connected -> nothing can execute the command; no emit,
        # no error.
        proxy.connected_clients = 0
        on_stack_received("PAN EHAM")
        assert fake_socketio.count("stack_command") == 0

    def test_ignored_when_reconnection_disallowed(self, proxy, fake_socketio):
        proxy.allow_reconnection = False
        proxy.last_successful_update = 42.0
        on_stack_received("PAN EHAM")
        assert fake_socketio.count("stack_command") == 0
        assert proxy.last_successful_update == 42.0  # liveness untouched


class TestStackActiveNodeFiltering:
    """A background node's forwarded PAN/ZOOM must not move the map."""

    ACTIVE = b"\xaa\xaa\xaa\xaa\x81"
    OTHER = b"\xbb\xbb\xbb\xbb\x82"

    def _activate(self, proxy, fake_client):
        """Wire the proxy so _get_safe_active_node() resolves to ACTIVE."""
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = self.ACTIVE
        proxy.tracked_nodes[self.ACTIVE.hex()] = {"status": "init", "time": "0"}

    def test_active_node_command_is_forwarded(self, proxy, fake_client, fake_socketio):
        self._activate(proxy, fake_client)
        on_stack_received("PAN EHAM", sender_id=self.ACTIVE)
        assert fake_socketio.last("stack_command")["command"] == "PAN EHAM"

    def test_background_node_command_is_dropped(
        self, proxy, fake_client, fake_socketio
    ):
        self._activate(proxy, fake_client)
        on_stack_received("PAN KJFK; ZOOM 4", sender_id=self.OTHER)
        assert fake_socketio.count("stack_command") == 0

    def test_background_node_still_counts_as_liveness(self, proxy, fake_client):
        self._activate(proxy, fake_client)
        proxy.last_successful_update = 42.0
        on_stack_received("PAN KJFK", sender_id=self.OTHER)
        assert proxy.last_successful_update != 42.0

    def test_unknown_sender_is_accepted(self, proxy, fake_client, fake_socketio):
        self._activate(proxy, fake_client)
        on_stack_received("PAN EHAM")
        assert fake_socketio.count("stack_command") == 1

    def test_accepted_while_active_node_unresolved(self, proxy, fake_socketio):
        # Early in connection setup there is no active node yet.
        on_stack_received("PAN EHAM", sender_id=self.OTHER)
        assert fake_socketio.count("stack_command") == 1


class TestResetHandler:
    def test_clears_shapes_and_emits(self, proxy, fake_socketio):
        sender_hex = b"NODE1".hex()
        proxy.poly_data_by_node[sender_hex] = {"polys": {"a": {}}}
        on_reset_received(sender_id=b"NODE1")
        assert sender_hex not in proxy.poly_data_by_node
        assert fake_socketio.count("reset") == 1

    def test_clears_cached_aircraft_and_emits_empty_acdata(self, proxy, fake_socketio):
        from WebATM.utils import empty_traffic_data

        proxy.traffic_data = {"id": ["GHOST1", "GHOST2"], "lat": [1.0, 2.0]}
        on_reset_received(sender_id=b"NODE1")
        # Canonical empty payload shape (matches the disconnect clear path).
        assert proxy.traffic_data == empty_traffic_data()
        assert fake_socketio.last("acdata") == empty_traffic_data()

    def test_clears_cached_aircraft_with_no_clients_connected(
        self, proxy, fake_socketio
    ):
        # The initial_data snapshot serves proxy.traffic_data verbatim, and a
        # paused/idle sim may send no further ACDATA to overwrite it — so a
        # reset with nobody connected must still clear the cache, or the next
        # page load renders the pre-reset aircraft (ghosts).
        from WebATM.utils import empty_traffic_data

        proxy.connected_clients = 0
        proxy.traffic_data = {"id": ["GHOST1"], "lat": [1.0]}
        proxy.sim_data = {"simt": 3600.0, "scenname": "demo"}
        on_reset_received(sender_id=b"NODE1")
        assert proxy.traffic_data == empty_traffic_data()
        assert proxy.sim_data == {}
        assert fake_socketio.count("acdata") == 0  # nobody to emit to

    def test_ignored_when_reconnection_disallowed(self, proxy, fake_socketio):
        proxy.allow_reconnection = False
        on_reset_received()
        assert fake_socketio.count("reset") == 0


class TestResetActiveNodeScoping:
    """A RESET only affects the node that sent it: browsers display the active
    node, so a background node's reset must neither delete the active node's
    stored shapes nor emit the map-wiping ``poly``/``polyline``/``reset``
    events (which clear aircraft, selection and shapes frontend-side)."""

    def _activate(self, proxy, fake_client, active_bytes):
        """Wire the proxy so _get_safe_active_node() resolves to active_bytes."""
        active_hex = active_bytes.hex()
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = active_bytes
        proxy.tracked_nodes[active_hex] = {"status": "init", "time": "00:00:00"}
        return active_hex

    def test_background_node_reset_leaves_active_display_alone(
        self, proxy, fake_client, fake_socketio
    ):
        active = b"\xaa\xaa\xaa\xaa\x81"
        active_hex = self._activate(proxy, fake_client, active)
        other = b"\xbb\xbb\xbb\xbb\x81"
        other_hex = other.hex()
        proxy.tracked_nodes[other_hex] = {"status": "init", "time": "00:00:00"}
        proxy.poly_data_by_node = {
            active_hex: {"polys": {"keep": {}}},
            other_hex: {"polys": {"stale": {}}},
        }
        proxy.polyline_data_by_node = {active_hex: {"polys": {"keep": {}}}}
        proxy.traffic_data = {"id": ["ACTIVE1"], "lat": [1.0]}
        proxy.sim_data = {"simt": 120.0, "scenname": "ACTIVE"}

        on_reset_received(sender_id=other)

        # The resetting node's shapes are dropped, the active node's are kept.
        assert other_hex not in proxy.poly_data_by_node
        assert proxy.poly_data_by_node[active_hex] == {"polys": {"keep": {}}}
        assert proxy.polyline_data_by_node[active_hex] == {"polys": {"keep": {}}}
        # The active node's cached aircraft and sim info survive a background reset.
        assert proxy.traffic_data == {"id": ["ACTIVE1"], "lat": [1.0]}
        assert proxy.sim_data == {"simt": 120.0, "scenname": "ACTIVE"}
        # Nothing display-clearing reaches the browser.
        assert fake_socketio.count("reset") == 0
        assert fake_socketio.count("acdata") == 0
        assert fake_socketio.count("poly") == 0
        assert fake_socketio.count("polyline") == 0

    def test_active_node_reset_clears_and_emits(
        self, proxy, fake_client, fake_socketio
    ):
        from WebATM.utils import empty_traffic_data

        active = b"\xaa\xaa\xaa\xaa\x81"
        active_hex = self._activate(proxy, fake_client, active)
        proxy.poly_data_by_node = {active_hex: {"polys": {"stale": {}}}}
        proxy.traffic_data = {"id": ["OLD1"], "lat": [1.0]}

        on_reset_received(sender_id=active)

        assert active_hex not in proxy.poly_data_by_node
        assert proxy.traffic_data == empty_traffic_data()
        assert fake_socketio.count("reset") == 1
        assert fake_socketio.last("acdata") == empty_traffic_data()
        assert fake_socketio.last("poly") == {"polys": {}}
        assert fake_socketio.last("polyline") == {"polys": {}}

    def test_active_node_reset_clears_cached_sim_data(
        self, proxy, fake_client, fake_socketio
    ):
        # The 0.5 s backup timer and the initial_data snapshot serve
        # proxy.sim_data verbatim. Left uncleared, a reset pushes the
        # pre-reset clock/scenario/ntraf right back into the header the
        # browser just cleared, until the first post-reset SIMINFO arrives.
        active = b"\xaa\xaa\xaa\xaa\x81"
        self._activate(proxy, fake_client, active)
        proxy.sim_data = {"simt": 3600.0, "scenname": "demo", "ntraf": 8, "state": 2}

        on_reset_received(sender_id=active)

        assert proxy.sim_data == {}

    def test_unresolvable_sender_falls_back_to_active_node(
        self, proxy, fake_client, fake_socketio
    ):
        active = b"\xaa\xaa\xaa\xaa\x81"
        active_hex = self._activate(proxy, fake_client, active)
        proxy.poly_data_by_node = {active_hex: {"polys": {"stale": {}}}}

        on_reset_received()  # no sender resolvable -> active-node fallback

        assert active_hex not in proxy.poly_data_by_node
        assert fake_socketio.count("reset") == 1

    def test_no_sender_and_no_active_node_is_a_noop(self, proxy, fake_socketio):
        proxy.poly_data_by_node = {"somenode": {"polys": {"kept": {}}}}

        on_reset_received()

        assert proxy.poly_data_by_node == {"somenode": {"polys": {"kept": {}}}}
        assert fake_socketio.count("reset") == 0


class TestSmokeHandlers:
    """Handlers that currently just update bookkeeping; verify they are safe."""

    def test_request_handler(self, proxy):
        proxy.last_successful_update = 0
        on_request_received(["POLY"])
        assert proxy.last_successful_update > 0

    def test_placeholder_handlers_log_at_debug_only(self, proxy, caplog):
        # Placeholder handlers must not spam the application log above DEBUG.
        with caplog.at_level(logging.DEBUG, logger="WebATM"):
            on_request_received(["POLY"])
        assert caplog.records, "expected the placeholder handler to log"
        assert all(r.levelno == logging.DEBUG for r in caplog.records)

    def test_plot_handler(self, proxy):
        on_plot_received({"data": 1})  # should not raise
        # Real PLOT payloads are dicts, dispatched as keyword arguments
        # (regression: this used to raise TypeError inside the subscriber).
        on_plot_received(show=True)

    def test_showdialog_handler(self, proxy):
        on_showdialog_received({"dialog": "x"})
        on_showdialog_received(dialog="OPENFILE")
        on_showdialog_received(dialog="DOC", args="CRE")

    def test_simsettings_handler(self, proxy):
        on_simsettings_received({"setting": 1})

    def test_trails_handler(self, proxy):
        on_trails_received({"trail": []})

    def test_disallowed_reconnection_short_circuits(self, proxy):
        proxy.allow_reconnection = False
        proxy.last_successful_update = 0
        on_request_received(["POLY"])
        # Early-returns without updating the timestamp.
        assert proxy.last_successful_update == 0


class TestRoutedataHandler:
    def _activate(self, proxy, fake_client, active_bytes=b"\x01\x02"):
        """Wire the proxy so _get_safe_active_node() resolves to active_bytes."""
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = active_bytes
        proxy.tracked_nodes[active_bytes.hex()] = {"status": "init", "time": "0"}

    def test_no_active_node_short_circuits(self, proxy, fake_socketio):
        # No active node configured -> nothing emitted.
        on_routedata_received({"acid": "AC1"})
        assert fake_socketio.count("routedata") == 0

    def test_ignored_when_reconnection_disallowed(self, proxy, fake_socketio):
        proxy.allow_reconnection = False
        on_routedata_received({"acid": "AC1"})
        assert fake_socketio.count("routedata") == 0

    def test_route_for_active_traffic_is_emitted(
        self, proxy, fake_client, fake_socketio
    ):
        self._activate(proxy, fake_client)
        proxy.traffic_data = {"id": ["AC1", "AC2"]}

        on_routedata_received(
            {"acid": "AC1", "wplat": [52.0, 53.0], "wplon": [4.0, 5.0]}
        )

        assert fake_socketio.count("routedata") == 1

    def test_route_for_unknown_aircraft_is_dropped(
        self, proxy, fake_client, fake_socketio
    ):
        # A waypoint-carrying frame for an aircraft outside the active node's
        # traffic must not be forwarded (node-switch flicker guard).
        self._activate(proxy, fake_client)
        proxy.traffic_data = {"id": ["AC2"]}

        on_routedata_received(
            {"acid": "AC1", "wplat": [52.0, 53.0], "wplon": [4.0, 5.0]}
        )

        assert fake_socketio.count("routedata") == 0

    def test_clear_frame_for_deleted_aircraft_is_emitted(
        self, proxy, fake_client, fake_socketio
    ):
        # Regression: BlueSky broadcasts waypoint-less ROUTEDATA frames to
        # clear a route (e.g. after the aircraft is deleted). These must pass
        # the traffic filter even though the aircraft is gone, so clients can
        # invalidate their cached route.
        self._activate(proxy, fake_client)
        proxy.traffic_data = {"id": ["AC2"]}  # AC1 already deleted

        on_routedata_received({"acid": "AC1"})

        assert fake_socketio.count("routedata") == 1

    def test_empty_waypoint_list_counts_as_clear_frame(
        self, proxy, fake_client, fake_socketio
    ):
        self._activate(proxy, fake_client)
        proxy.traffic_data = {"id": ["AC2"]}

        on_routedata_received({"acid": "AC1", "wplat": [], "wplon": []})

        assert fake_socketio.count("routedata") == 1

    def test_only_active_node_sender_is_emitted(
        self, proxy, fake_client, fake_socketio
    ):
        # Regression: a background node keeps sending its selected aircraft's
        # route (and route-clear frames); callsigns are only unique per node.
        self._activate(proxy, fake_client)
        proxy.traffic_data = {"id": ["AC1"]}
        fake_client.context.action = b"R"
        route = {"acid": "AC1", "wplat": [52.0, 53.0], "wplon": [4.0, 5.0]}

        fake_client.context.sender_id = b"\x01\x03"
        on_routedata_received(route)
        on_routedata_received({"acid": "AC1"})
        assert fake_socketio.count("routedata") == 0

        fake_client.context.sender_id = b"\x01\x02"
        on_routedata_received(route)
        assert fake_socketio.count("routedata") == 1

    def test_payload_without_acid_is_ignored(self, proxy, fake_client, fake_socketio):
        self._activate(proxy, fake_client)

        on_routedata_received({"wplat": [52.0]})
        on_routedata_received("not-a-dict")

        assert fake_socketio.count("routedata") == 0


class TestSeparatePolyAndPolyline:
    def test_separates_by_shape_field(self):
        poly_data = {
            "polys": {
                "area1": {
                    "shape": "POLY",
                    "coordinates": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                },
                "line1": {"shape": "LINE", "coordinates": [1.0, 2.0, 3.0, 4.0]},
            }
        }
        result = _separate_poly_and_polyline_data(poly_data)
        assert "area1" in result["polygons"]["polys"]
        assert "line1" in result["polylines"]["polys"]

    def test_line_coordinates_split_into_lat_lon(self):
        poly_data = {
            "polys": {
                "line1": {"shape": "LINE", "coordinates": [10.0, 20.0, 30.0, 40.0]},
            }
        }
        result = _separate_poly_and_polyline_data(poly_data)
        line = result["polylines"]["polys"]["line1"]
        assert line["lat"] == [10.0, 30.0]
        assert line["lon"] == [20.0, 40.0]

    def test_polyalt_converted_to_poly(self):
        poly_data = {
            "polys": {
                "alt1": {
                    "shape": "POLYALT",
                    "coordinates": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                },
            }
        }
        result = _separate_poly_and_polyline_data(poly_data)
        assert result["polygons"]["polys"]["alt1"]["shape"] == "POLY"

    def test_poly_without_shape_defaults_to_polygon(self):
        poly_data = {"polys": {"area": {"coordinates": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]}}}
        result = _separate_poly_and_polyline_data(poly_data)
        assert "area" in result["polygons"]["polys"]

    def test_box_expanded_to_four_corner_polygon(self):
        # BlueSky sends a BOX as two opposite corners [lat0, lon0, lat1, lon1].
        poly_data = {
            "polys": {
                "box1": {"shape": "BOX", "coordinates": [48.0, 2.0, 49.0, 3.0]},
            }
        }
        result = _separate_poly_and_polyline_data(poly_data)
        box = result["polygons"]["polys"]["box1"]
        assert box["shape"] == "POLY"
        # Four corners of the axis-aligned rectangle.
        assert box["lat"] == [48.0, 48.0, 49.0, 49.0]
        assert box["lon"] == [2.0, 3.0, 3.0, 2.0]

    def test_circle_tessellated_into_polygon_ring(self):
        # BlueSky sends a CIRCLE as [clat, clon, radius_nm].
        poly_data = {
            "polys": {
                "circ1": {"shape": "CIRCLE", "coordinates": [45.0, 5.0, 10.0]},
            }
        }
        result = _separate_poly_and_polyline_data(poly_data)
        circ = result["polygons"]["polys"]["circ1"]
        assert circ["shape"] == "POLY"
        # A full ring of points, all offset from the centre by ~radius/60 deg.
        assert len(circ["lat"]) == len(circ["lon"]) > 8
        # First point sits due north of the centre (theta = 0): dlat = 10/60.
        assert circ["lat"][0] == pytest.approx(45.0 + 10.0 / 60.0)
        assert circ["lon"][0] == pytest.approx(5.0)
        # Every ring point stays within the bounding radius of the centre.
        max_dlat = max(abs(v - 45.0) for v in circ["lat"])
        assert max_dlat == pytest.approx(10.0 / 60.0)

    def test_finite_altitudes_passed_through_for_3d(self):
        # amvlab BlueSky publishes top/bottom (metres) for a 3D volume.
        poly_data = {
            "polys": {
                "vol1": {
                    "shape": "POLYALT",
                    "coordinates": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                    "top": 3000.0,
                    "bottom": 500.0,
                },
            }
        }
        result = _separate_poly_and_polyline_data(poly_data)
        vol = result["polygons"]["polys"]["vol1"]
        assert vol["top"] == 3000.0
        assert vol["bottom"] == 500.0

    def test_box_altitudes_passed_through(self):
        # A BOX with a vertical extent should also carry top/bottom to the 3D path.
        poly_data = {
            "polys": {
                "box3d": {
                    "shape": "BOX",
                    "coordinates": [48.0, 2.0, 49.0, 3.0],
                    "top": 3048.0,
                    "bottom": 610.0,
                },
            }
        }
        result = _separate_poly_and_polyline_data(poly_data)
        box = result["polygons"]["polys"]["box3d"]
        assert box["shape"] == "POLY"
        assert box["lat"] == [48.0, 48.0, 49.0, 49.0]
        assert box["top"] == 3048.0
        assert box["bottom"] == 610.0

    def test_unbounded_sentinel_altitudes_dropped(self):
        # BlueSky's +/-1e9 "unbounded" sentinels must not reach the 3D renderer.
        poly_data = {
            "polys": {
                "flat": {
                    "shape": "POLY",
                    "coordinates": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                    "top": 1e9,
                    "bottom": -1e9,
                },
            }
        }
        result = _separate_poly_and_polyline_data(poly_data)
        flat = result["polygons"]["polys"]["flat"]
        assert "top" not in flat
        assert "bottom" not in flat

    def test_vanilla_bluesky_without_altitudes_stays_flat(self):
        # Vanilla BlueSky sends no top/bottom - shape must render flat (no keys).
        poly_data = {
            "polys": {
                "z": {"shape": "POLY", "coordinates": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]},
            }
        }
        result = _separate_poly_and_polyline_data(poly_data)
        z = result["polygons"]["polys"]["z"]
        assert "top" not in z
        assert "bottom" not in z

    def test_partial_bound_keeps_finite_side_only(self):
        # Only a finite ceiling: keep top, drop the sentinel floor.
        poly_data = {
            "polys": {
                "ceil": {
                    "shape": "POLY",
                    "coordinates": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                    "top": 2000.0,
                    "bottom": -1e9,
                },
            }
        }
        result = _separate_poly_and_polyline_data(poly_data)
        ceil = result["polygons"]["polys"]["ceil"]
        assert ceil["top"] == 2000.0
        assert "bottom" not in ceil

    def test_box_with_malformed_coordinates_kept_as_polygon(self):
        # Too few values to be a box - stored without lat/lon (frontend skips it)
        # rather than raising.
        poly_data = {"polys": {"bad": {"shape": "BOX", "coordinates": [1.0, 2.0]}}}
        result = _separate_poly_and_polyline_data(poly_data)
        assert "bad" in result["polygons"]["polys"]
        assert "lat" not in result["polygons"]["polys"]["bad"]

    def test_unexpected_format_treated_as_polygons(self):
        result = _separate_poly_and_polyline_data({"unexpected": True})
        assert result["polygons"] == {"unexpected": True}


class TestPolyReceivedHandler:
    def test_stores_poly_data_by_node(self, proxy, fake_client):
        proxy.bluesky_client = fake_client
        fake_client.context.sender_id = b"NODE1"
        data = {
            "polys": {
                "area1": {
                    "shape": "POLY",
                    "coordinates": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                }
            }
        }
        on_poly_received(data)
        sender_hex = b"NODE1".hex()
        assert sender_hex in proxy.poly_data_by_node
        assert "area1" in proxy.poly_data_by_node[sender_hex]["polys"]

    def test_ignored_when_reconnection_disallowed(self, proxy):
        proxy.allow_reconnection = False
        on_poly_received({"polys": {}})
        assert proxy.poly_data_by_node == {}


class TestPolySharedStateActions:
    """POLY messages carry a shared-state action on the client context (the
    [action, payload] wrapper is stripped before dispatch): Delete removes the
    named shapes, Replace overwrites the stored set, and partial Updates patch
    the stored shape instead of replacing it (regression: DEL left deleted
    areas on the map forever, and COLOR wiped a shape's geometry)."""

    AREA = {"shape": "POLY", "coordinates": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]}
    LINE = {"shape": "LINE", "coordinates": [1.0, 2.0, 3.0, 4.0]}

    def _activate(self, proxy, fake_client, sender=b"NODE1"):
        """Wire the proxy so the sender is also the active node (emits fire)."""
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = sender
        fake_client.context.sender_id = sender
        proxy.tracked_nodes[sender.hex()] = {"status": "init", "time": "0"}
        return sender.hex()

    def test_delete_action_removes_stored_shape(
        self, proxy, fake_client, fake_socketio
    ):
        sender_hex = self._activate(proxy, fake_client)
        on_poly_received({"polys": {"area1": dict(self.AREA)}})
        assert "area1" in proxy.poly_data_by_node[sender_hex]["polys"]

        fake_client.context.action = b"D"
        on_poly_received({"polys": ["area1"]})

        assert "area1" not in proxy.poly_data_by_node[sender_hex]["polys"]
        assert fake_socketio.last("poly") == {"polys": {}}

    def test_delete_action_removes_stored_polyline(
        self, proxy, fake_client, fake_socketio
    ):
        sender_hex = self._activate(proxy, fake_client)
        on_poly_received({"polys": {"line1": dict(self.LINE)}})
        assert "line1" in proxy.polyline_data_by_node[sender_hex]["polys"]

        fake_client.context.action = b"D"
        on_poly_received({"polys": ["line1"]})

        assert "line1" not in proxy.polyline_data_by_node[sender_hex]["polys"]
        assert fake_socketio.last("polyline") == {"polys": {}}

    def test_partial_update_preserves_geometry(self, proxy, fake_client):
        sender_hex = self._activate(proxy, fake_client)
        on_poly_received({"polys": {"area1": dict(self.AREA)}})

        fake_client.context.action = b"U"
        on_poly_received({"polys": {"area1": {"color": [255, 0, 0]}}})

        stored = proxy.poly_data_by_node[sender_hex]["polys"]["area1"]
        assert stored["color"] == [255, 0, 0]
        assert stored["lat"] == [1.0, 3.0, 5.0]  # geometry survives the patch

    def test_partial_update_routes_to_polyline_store(self, proxy, fake_client):
        # A partial update has no 'shape' field and would default to the
        # polygon bucket; it must reach the store that already holds the shape.
        sender_hex = self._activate(proxy, fake_client)
        on_poly_received({"polys": {"line1": dict(self.LINE)}})

        fake_client.context.action = b"U"
        on_poly_received({"polys": {"line1": {"color": [0, 255, 0]}}})

        assert proxy.polyline_data_by_node[sender_hex]["polys"]["line1"]["color"] == [
            0,
            255,
            0,
        ]
        assert "line1" not in proxy.poly_data_by_node[sender_hex]["polys"]

    def test_replace_action_overwrites_stored_shapes(self, proxy, fake_client):
        sender_hex = self._activate(proxy, fake_client)
        on_poly_received({"polys": {"stale": dict(self.AREA)}})

        fake_client.context.action = b"R"
        on_poly_received({"polys": {"fresh": dict(self.AREA)}})

        polys = proxy.poly_data_by_node[sender_hex]["polys"]
        assert "stale" not in polys
        assert "fresh" in polys

    def test_update_action_merges_new_shapes(self, proxy, fake_client):
        sender_hex = self._activate(proxy, fake_client)
        fake_client.context.action = b"U"
        on_poly_received({"polys": {"area1": dict(self.AREA)}})
        on_poly_received({"polys": {"area2": dict(self.AREA)}})

        polys = proxy.poly_data_by_node[sender_hex]["polys"]
        assert set(polys) == {"area1", "area2"}

    def test_redefining_line_as_poly_moves_it_to_the_polygon_store(
        self, proxy, fake_client
    ):
        # BlueSky's defineArea overwrites an existing name with a shape of any
        # kind and publishes it as a plain Update. Regression: the full POLY
        # definition was routed into the polyline store (the partial-update
        # heuristic only checked the name), so the area rendered as a line.
        sender_hex = self._activate(proxy, fake_client)
        fake_client.context.action = b"U"
        on_poly_received({"polys": {"z1": dict(self.LINE)}})

        on_poly_received({"polys": {"z1": dict(self.AREA)}})

        assert "z1" in proxy.poly_data_by_node[sender_hex]["polys"]
        assert "z1" not in proxy.polyline_data_by_node[sender_hex]["polys"]
        assert proxy.poly_data_by_node[sender_hex]["polys"]["z1"]["shape"] == "POLY"

    def test_redefining_poly_as_line_evicts_the_stale_polygon(self, proxy, fake_client):
        # Regression: the new polyline was stored, but the old polygon stayed
        # in the polygon store, so both kept being emitted and the map
        # flickered between the stale area and the new line.
        sender_hex = self._activate(proxy, fake_client)
        fake_client.context.action = b"U"
        on_poly_received({"polys": {"z2": dict(self.AREA)}})

        on_poly_received({"polys": {"z2": dict(self.LINE)}})

        assert "z2" not in proxy.poly_data_by_node[sender_hex]["polys"]
        assert "z2" in proxy.polyline_data_by_node[sender_hex]["polys"]

    def test_partial_update_for_unknown_shape_is_dropped(self, proxy, fake_client):
        # A partial update (no 'shape' field) for a name in neither store
        # must not create a geometry-less ghost entry the frontend can't
        # render.
        sender_hex = self._activate(proxy, fake_client)
        fake_client.context.action = b"U"

        on_poly_received({"polys": {"ghost": {"color": [255, 0, 0]}}})

        assert "ghost" not in proxy.poly_data_by_node[sender_hex]["polys"]
        assert "ghost" not in proxy.polyline_data_by_node[sender_hex]["polys"]

    def test_color_of_trimmed_shape_does_not_evict_live_shapes(
        self, proxy, fake_client
    ):
        # Regression: with six areas defined, the per-kind cap trims z1 from
        # the store while BlueSky still knows it, so COLOR z1 arrives as a
        # partial update for an unstored shape. Storing that fragment made
        # the cap evict the live z2, which browsers then deleted from the map.
        sender_hex = self._activate(proxy, fake_client)
        fake_client.context.action = b"U"
        for i in range(1, 7):
            on_poly_received({"polys": {f"z{i}": dict(self.AREA)}})
        polys = proxy.poly_data_by_node[sender_hex]["polys"]
        assert set(polys) == {"z2", "z3", "z4", "z5", "z6"}  # cap trimmed z1

        on_poly_received({"polys": {"z1": {"color": [255, 0, 0]}}})

        # Re-read: the handler publishes updates as fresh envelopes.
        polys = proxy.poly_data_by_node[sender_hex]["polys"]
        assert set(polys) == {"z2", "z3", "z4", "z5", "z6"}

    def test_full_redefinition_replaces_stale_fields(self, proxy, fake_client):
        # defineArea creates a fresh server-side Shape, so fields of the old
        # one (a previous COLOR, POLYALT bounds) no longer exist there; a full
        # definition must replace the stored entry, not merge into it.
        sender_hex = self._activate(proxy, fake_client)
        fake_client.context.action = b"U"
        volume = dict(self.AREA, shape="POLYALT", top=3000.0, bottom=500.0)
        on_poly_received({"polys": {"z3": volume}})
        on_poly_received({"polys": {"z3": {"color": [255, 0, 0]}}})

        on_poly_received({"polys": {"z3": dict(self.AREA)}})

        stored = proxy.poly_data_by_node[sender_hex]["polys"]["z3"]
        assert "color" not in stored
        assert "top" not in stored
        assert stored["lat"] == [1.0, 3.0, 5.0]


class TestPublishedPayloadsAreSwapped:
    """Handlers must publish cmddict/shape updates by swapping in fresh
    objects, never by mutating the published ones in place. The published
    objects are shared: get_current_data() hands them to the Socket.IO
    connect handler, which JSON-encodes them on its own thread while the
    network-timer thread dispatches the next STACKCMDS/POLY message.
    In-place mutation let a connecting browser capture them half-done
    (regression: an empty cmddict between clear() and update(), killing
    console autocomplete/validation until the next STACKCMDS; a shape
    store caught above the trim cap or mid-merge)."""

    AREA = {"shape": "POLY", "coordinates": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]}

    def _activate(self, proxy, fake_client, sender=b"NODE1"):
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        fake_client.act_id = sender
        fake_client.context.sender_id = sender
        proxy.tracked_nodes[sender.hex()] = {"status": "init", "time": "0"}
        return sender.hex()

    def test_stackcmds_replace_swaps_cmddict(self, proxy, fake_client):
        active = b"\xaa\xaa\xaa\xaa\x81"
        self._activate(proxy, fake_client, active)
        snapshot = proxy.cmddict
        seeded = dict(snapshot)

        fake_client.context.action = b"R"
        on_stackcmds_received({"cmddict": {"CRE": "acid,type"}})

        assert proxy.cmddict == {"CRE": "acid,type"}
        assert snapshot == seeded  # the captured reference never changes

    def test_stackcmds_merge_swaps_cmddict(self, proxy, fake_client):
        active = b"\xaa\xaa\xaa\xaa\x81"
        self._activate(proxy, fake_client, active)
        snapshot = proxy.cmddict
        seeded = dict(snapshot)

        fake_client.context.action = b"U"
        on_stackcmds_received({"cmddict": {"CRE": "acid,type"}})

        assert proxy.cmddict == {**seeded, "CRE": "acid,type"}
        assert snapshot == seeded

    def test_poly_update_swaps_envelope(self, proxy, fake_client):
        sender_hex = self._activate(proxy, fake_client)
        fake_client.context.action = b"U"
        on_poly_received({"polys": {"area1": dict(self.AREA)}})
        envelope = proxy.poly_data_by_node[sender_hex]
        entry = envelope["polys"]["area1"]

        on_poly_received({"polys": {"area1": {"color": [255, 0, 0]}}})

        assert "color" not in entry  # captured entry untouched
        assert proxy.poly_data_by_node[sender_hex]["polys"]["area1"]["color"] == [
            255,
            0,
            0,
        ]

    def test_poly_delete_swaps_envelope(self, proxy, fake_client):
        sender_hex = self._activate(proxy, fake_client)
        fake_client.context.action = b"U"
        on_poly_received({"polys": {"area1": dict(self.AREA)}})
        envelope = proxy.poly_data_by_node[sender_hex]

        fake_client.context.action = b"D"
        on_poly_received({"polys": ["area1"]})

        assert "area1" in envelope["polys"]  # captured envelope untouched
        assert "area1" not in proxy.poly_data_by_node[sender_hex]["polys"]

    def test_initial_data_snapshot_is_isolated(self, proxy, fake_client):
        """End to end: a snapshot taken for a connecting browser must not
        change when later STACKCMDS/POLY messages arrive."""
        sender = b"\xaa\xaa\xaa\xaa\x81"
        sender_hex = self._activate(proxy, fake_client, sender)
        fake_client.context.action = b"R"
        on_stackcmds_received({"cmddict": {"CRE": "acid,type"}})
        fake_client.context.action = b"U"
        on_poly_received({"polys": {"area1": dict(self.AREA)}})

        import copy

        snapshot = proxy.get_current_data()
        expected = copy.deepcopy(snapshot)

        fake_client.context.action = b"R"
        on_stackcmds_received({"cmddict": {"DEST": "acid,wpname"}})
        fake_client.context.action = b"D"
        on_poly_received({"polys": ["area1"]})

        assert snapshot["cmddict"] == expected["cmddict"]
        assert snapshot["poly_data"] == expected["poly_data"]
        assert snapshot["polyline_data"] == expected["polyline_data"]
        # The live state did move on.
        assert proxy.cmddict == {"DEST": "acid,wpname"}
        assert "area1" not in proxy.poly_data_by_node[sender_hex]["polys"]


class TestDefwptHandler:
    """DEFWPT payloads as amvlab BlueSky sends them (captured from a live server)."""

    NODE = b"NODE\x81"

    @pytest.fixture
    def defwpt(self, proxy, fake_client):
        """Deliver one DEFWPT shared-state message from ``sender`` to the handler."""
        proxy.bluesky_client = fake_client
        proxy.running = True
        proxy.was_connected = True
        proxy.tracked_nodes[self.NODE.hex()] = {}
        fake_client.act_id = self.NODE

        def deliver(action, data, sender=self.NODE):
            fake_client.context.action = action
            fake_client.context.sender_id = sender
            on_defwpt_received(data)

        return deliver

    def test_extend_adds_waypoints_and_emits_the_full_list(
        self, proxy, fake_socketio, defwpt
    ):
        defwpt(b"E", {"custwplbl": ["ALPHA"], "custwplat": [52.0], "custwplon": [4.0]})
        defwpt(
            b"E",
            {
                "custwplbl": ["BRAVO", "CHARL"],
                "custwplat": [53.0, 51.0],
                "custwplon": [5.0, 3.0],
            },
        )

        assert fake_socketio.last("defwpt") == {
            "waypoints": [
                {"name": "ALPHA", "lat": 52.0, "lon": 4.0},
                {"name": "BRAVO", "lat": 53.0, "lon": 5.0},
                {"name": "CHARL", "lat": 51.0, "lon": 3.0},
            ]
        }

    def test_append_with_scalar_fields_adds_one_waypoint(
        self, proxy, fake_socketio, defwpt
    ):
        defwpt(b"A", {"custwplbl": "ALPHA", "custwplat": 52, "custwplon": 4})
        assert fake_socketio.last("defwpt") == {
            "waypoints": [{"name": "ALPHA", "lat": 52.0, "lon": 4.0}]
        }

    def test_delete_removes_the_newest_waypoint_of_that_name(
        self, proxy, fake_socketio, defwpt
    ):
        defwpt(
            b"E",
            {
                "custwplbl": ["ALPHA", "BRAVO", "ALPHA"],
                "custwplat": [52.0, 53.0, 10.0],
                "custwplon": [4.0, 5.0, 20.0],
            },
        )
        defwpt(b"D", {"custwplbl": "ALPHA"})

        assert fake_socketio.last("defwpt") == {
            "waypoints": [
                {"name": "ALPHA", "lat": 52.0, "lon": 4.0},
                {"name": "BRAVO", "lat": 53.0, "lon": 5.0},
            ]
        }

    def test_delete_of_unknown_name_keeps_the_list(self, proxy, fake_socketio, defwpt):
        defwpt(b"E", {"custwplbl": ["ALPHA"], "custwplat": [52.0], "custwplon": [4.0]})
        defwpt(b"D", {"custwplbl": "NOPE"})
        assert len(fake_socketio.last("defwpt")["waypoints"]) == 1

    def test_replace_overwrites_the_list(self, proxy, fake_socketio, defwpt):
        defwpt(b"E", {"custwplbl": ["ALPHA"], "custwplat": [52.0], "custwplon": [4.0]})
        defwpt(b"R", {"custwplbl": ["BRAVO"], "custwplat": [53.0], "custwplon": [5.0]})
        assert fake_socketio.last("defwpt") == {
            "waypoints": [{"name": "BRAVO", "lat": 53.0, "lon": 5.0}]
        }

    def test_incomplete_or_non_finite_entries_are_skipped(
        self, proxy, fake_socketio, defwpt
    ):
        defwpt(
            b"E",
            {
                "custwplbl": ["OK", "NANLAT", "TEXT", 7],
                "custwplat": [1.0, float("nan"), "x", 2.0],
                "custwplon": [2.0, 3.0, 4.0, 5.0],
            },
        )
        assert fake_socketio.last("defwpt") == {
            "waypoints": [{"name": "OK", "lat": 1.0, "lon": 2.0}]
        }

    def test_background_node_waypoints_are_stored_but_not_emitted(
        self, proxy, fake_socketio, defwpt
    ):
        other = b"NODE\x82"
        defwpt(
            b"E",
            {"custwplbl": ["BG"], "custwplat": [1.0], "custwplon": [2.0]},
            sender=other,
        )
        assert fake_socketio.count("defwpt") == 0
        assert proxy.custom_wpts_by_node[other.hex()] == [
            {"name": "BG", "lat": 1.0, "lon": 2.0}
        ]

    def test_published_list_is_swapped_not_mutated(self, proxy, defwpt):
        defwpt(b"E", {"custwplbl": ["ALPHA"], "custwplat": [52.0], "custwplon": [4.0]})
        published = proxy.custom_wpts_by_node[self.NODE.hex()]
        defwpt(b"E", {"custwplbl": ["BRAVO"], "custwplat": [53.0], "custwplon": [5.0]})
        defwpt(b"D", {"custwplbl": "ALPHA"})
        assert published == [{"name": "ALPHA", "lat": 52.0, "lon": 4.0}]

    def test_reset_of_the_active_node_clears_its_waypoints(
        self, proxy, fake_socketio, defwpt
    ):
        defwpt(b"E", {"custwplbl": ["ALPHA"], "custwplat": [52.0], "custwplon": [4.0]})
        on_reset_received("", sender_id=self.NODE)
        assert fake_socketio.last("defwpt") == {"waypoints": []}
        assert self.NODE.hex() not in proxy.custom_wpts_by_node

    def test_malformed_payload_is_ignored(self, proxy, fake_socketio, defwpt):
        defwpt(b"E", ["not", "a", "dict"])
        assert fake_socketio.count("defwpt") == 0

    def test_refreshes_the_liveness_timestamp(self, proxy, defwpt):
        proxy.last_successful_update = 0
        defwpt(b"E", {"custwplbl": ["ALPHA"], "custwplat": [52.0], "custwplon": [4.0]})
        assert proxy.last_successful_update > 0
