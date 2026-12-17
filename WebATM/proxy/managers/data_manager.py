"""Data emission and state management for the BlueSky proxy."""

import threading
import time
from typing import Any

from ...logger import get_logger
from ...utils import empty_sim_data, empty_traffic_data

logger = get_logger()


class DataManager:
    """Manage Socket.IO data emission, backup timers, and state clearing.

    Emits connection status, cleared-state payloads and periodic backup data
    to connected web clients, and provides the initial-page-load snapshot of
    the proxy's cached simulation state.
    """

    def __init__(self, proxy):
        """Initialize the data manager.

        Args:
            proxy (BlueSkyProxy): Parent proxy instance.
        """
        self.proxy = proxy

    def _emit_connection_status(self, connected):
        """Emit a ``connection_status`` event to connected web clients.

        Args:
            connected (bool): Whether the proxy is connected to BlueSky.
        """
        if self.proxy.socketio and self.proxy.connected_clients > 0:
            try:
                self.proxy.socketio.emit(
                    "connection_status",
                    {
                        "connected": connected,
                        "server_ip": self.proxy.server_ip,
                        "timestamp": time.time(),
                    },
                )
            except Exception:
                pass

    def _emit_cleared_data(self):
        """Emit empty payloads to clear aircraft, sim info and shapes.

        Sends a ``server_disconnected`` event followed by empty ``acdata``,
        ``siminfo``, ``poly``, ``polyline`` and ``defwpt`` events so the map
        fully resets when the BlueSky server goes away. ``server_disconnected`` goes FIRST:
        it opens the browser's deliberate-disconnect grace window, so the
        clearing payloads that follow cannot be mistaken for live data and
        flap the status back to connected for a moment.
        """
        if self.proxy.socketio and self.proxy.connected_clients > 0:
            try:
                self.proxy.socketio.emit(
                    "server_disconnected",
                    {"timestamp": time.time(), "reason": "BlueSky server disconnected"},
                )

                self.proxy.socketio.emit("acdata", empty_traffic_data())
                self.proxy.socketio.emit("siminfo", empty_sim_data("disconnected"))

                self.proxy.socketio.emit("poly", {"polys": {}})
                self.proxy.socketio.emit("polyline", {"polys": {}})
                self.proxy.socketio.emit("defwpt", {"waypoints": []})

                logger.info(
                    "Sent cleared data (aircraft, sim data, and shapes) to web clients"
                )
            except Exception as e:
                logger.error(f"Error emitting cleared data: {e}")

    def custom_waypoints(self):
        """Return the active node's waypoints as a ``defwpt`` payload.

        Returns:
            dict: ``{"waypoints": [{"name", "lat", "lon"}, ...]}``, empty when
            there is no active node.
        """
        active_node_id = self.proxy.node_mgr._get_safe_active_node()
        return {"waypoints": self.proxy.custom_wpts_by_node.get(active_node_id, [])}

    def _emit_custom_waypoints(self):
        """Emit the active node's complete waypoint list (``defwpt`` event)."""
        if self.proxy.socketio and self.proxy.connected_clients > 0:
            self.proxy.socketio.emit("defwpt", self.custom_waypoints())

    def start_backup_timer(self):
        """Start (or restart) the 0.5 s backup emission timer."""
        if self.proxy.backup_timer:
            self.proxy.backup_timer.cancel()
        self.proxy.backup_timer = threading.Timer(0.5, self.backup_data_emit)
        self.proxy.backup_timer.daemon = True
        self.proxy.backup_timer.start()

    def backup_data_emit(self):
        """Re-emit cached sim/traffic data and reschedule the backup timer.

        Safety net for web clients that connect between subscriber emissions:
        pushes the latest cached ``siminfo`` and ``acdata`` payloads, then
        schedules the next backup tick while the proxy is running.
        """
        if not self.proxy.running:
            return

        if self.proxy.socketio and self.proxy.connected_clients > 0:
            try:
                if self.proxy.sim_data:
                    self.proxy.socketio.emit("siminfo", self.proxy.sim_data)
                if self.proxy.traffic_data:
                    self.proxy.socketio.emit("acdata", self.proxy.traffic_data)
            except Exception:
                pass

        self.start_backup_timer()

    def _reset_cached_state(self):
        """Reset connection monitoring and drop all cached BlueSky state.

        The single implementation of "forget everything we knew about the
        server": tracked nodes/servers, data caches, emission throttles, map
        bounds and the command dictionary. Shared by every teardown path
        (``stop_client``, ``ConnectionManager.close`` and
        ``_handle_disconnection``) so the paths cannot drift apart.
        """
        self.proxy.was_connected = False
        self.proxy.connection_failures = 0
        self.proxy.last_successful_update = time.time()

        self.proxy.tracked_nodes.clear()
        self.proxy.tracked_servers.clear()

        self.proxy.traffic_data = {}
        self.proxy.sim_data = {}
        self.proxy.trail_mgr.clear()
        self.proxy.poly_data_by_node.clear()
        self.proxy.polyline_data_by_node.clear()
        self.proxy.custom_wpts_by_node.clear()

        self.proxy.last_siminfo_emit = 0
        self.proxy.last_acdata_emit = 0
        self.proxy.last_node_info_emit = 0

        # Swap rather than clear() in place: snapshots hold the old dict.
        self.proxy.cmddict = {}

    def _emit_disconnected_state(self, was_connected):
        """Tell browsers the BlueSky link is gone.

        Always refreshes the (now empty) node list. When the proxy had
        actually been connected, also flips ``connection_status`` and sends
        the map-clearing payloads, so every browser — not just the one that
        initiated the disconnect — drops the stale traffic instead of
        showing a frozen "connected" map until its no-data timeout fires.

        Args:
            was_connected (bool): Whether the proxy was connected before the
                teardown began (captured before the state reset clears it).
        """
        if was_connected:
            self._emit_connection_status(False)
            self._emit_cleared_data()
        self.proxy.node_mgr._emit_node_info()

    def _clear_state(self, context="disconnect"):
        """Clear all cached client state after a stop or disconnect.

        Args:
            context (str): Cleanup context — ``"disconnect"`` for
                reconnection, ``"manual"`` for a user-initiated disconnect,
                ``"shutdown"`` for app termination. Only affects the final
                log message.
        """
        was_connected = self.proxy.was_connected
        self._reset_cached_state()
        self._emit_disconnected_state(was_connected)

        if context == "shutdown":
            logger.info("Shutdown complete")
        elif context == "manual":
            logger.info("Disconnected from BlueSky server")
        else:
            logger.info("Client stopped - Ready for new connection")

    def get_current_data(self) -> dict[str, Any]:
        """Build the simulation state snapshot for an initial page load.

        Shapes (polygons/polylines) are only included for the currently
        active node.

        Returns:
            dict[str, Any]: Snapshot with ``traffic_data``, ``sim_data``,
                ``poly_data``, ``polyline_data``, ``cmddict``,
                ``connection_status``, ``node_info`` and a ``timestamp``.
        """
        active_node_id = self.proxy.node_mgr._get_safe_active_node()

        # Holding references is safe here: every published payload below
        # (traffic/sim caches, shape envelopes, cmddict) is swapped whole on
        # update, never mutated in place, so the network-timer thread cannot
        # tear this snapshot while a Socket.IO thread JSON-encodes it.
        poly_data = {}
        polyline_data = {}
        if active_node_id:
            poly_data = self.proxy.poly_data_by_node.get(active_node_id, {})
            polyline_data = self.proxy.polyline_data_by_node.get(active_node_id, {})

        return {
            "traffic_data": self.proxy.traffic_data,
            "sim_data": self.proxy.sim_data,
            "poly_data": poly_data,
            "polyline_data": polyline_data,
            "cmddict": self.proxy.cmddict,
            "connection_status": {
                "connected": self.proxy.is_connected,
                "server_ip": self.proxy.server_ip,
                "last_update": self.proxy.last_successful_update,
            },
            # Same serialized shape as the node_info event (no raw bytes).
            "node_info": self.proxy.node_mgr.serialize_node_info(),
            "timestamp": time.time(),
        }
