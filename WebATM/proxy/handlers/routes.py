"""Route data handler for aircraft route visualization."""

from ...logger import get_logger
from ...utils import make_json_serializable
from ._base import active_proxy, is_active_node, shared_context

logger = get_logger()


def on_routedata_received(data):
    """Handle ROUTEDATA events carrying an aircraft's route.

    Serializes the route and emits a ``routedata`` event to connected web
    clients. Background nodes' frames are dropped: a node keeps sending a
    selected aircraft's route straight to this client after the user switches
    away (so the actonly subscription does not filter it), and callsigns are
    only unique per node.

    Waypoint frames are also dropped when the aircraft is not in the cached
    traffic. Waypoint-less frames are BlueSky's route-clear broadcasts and
    skip that check — the aircraft may already be deleted, and clients need
    them to drop their cached route.

    Args:
        data (dict): ROUTEDATA payload with the aircraft ID (``acid``) and,
            for route updates, waypoint arrays (``wplat``, ``wplon``, ...).
    """
    proxy = active_proxy()
    if not proxy:
        return

    if not proxy._get_safe_active_node():
        logger.debug("Route data ignored - no active node available")
        return

    if not is_active_node(proxy, shared_context(proxy)[0]):
        return

    route_aircraft_id = data.get("acid") if isinstance(data, dict) else None
    if not route_aircraft_id:
        logger.debug("Route data ignored - no aircraft ID found")
        return

    wplat = data.get("wplat")
    has_waypoints = wplat is not None and len(wplat) > 0
    if has_waypoints and proxy.traffic_data:
        if route_aircraft_id not in proxy.traffic_data.get("id", []):
            return

    route_data = make_json_serializable(data)

    if proxy.socketio and proxy.connected_clients > 0:
        try:
            proxy.socketio.emit("routedata", route_data)
        except Exception:
            # Emission errors (e.g. disconnected clients) are non-fatal
            pass
