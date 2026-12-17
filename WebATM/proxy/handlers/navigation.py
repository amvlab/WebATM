"""Navigation handler for DEFWPT (user-defined waypoint) events.

BlueSky's DEFWPT publisher has no payload getter, so it cannot replay the
list on a REQUEST: the proxy's per-node store is the only record, and it is
what browsers are served on connect and node switch.
"""

import math

from ...logger import get_logger
from ._base import DELETE_ACTION, REPLACE_ACTIONS, active_proxy, shared_context

logger = get_logger()

_FIELDS = ("custwplbl", "custwplat", "custwplon")


def _as_list(value):
    """Return a payload field as a list (BlueSky sends a scalar or a list)."""
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _is_coordinate(value):
    return isinstance(value, (int, float)) and math.isfinite(value)


def _waypoints_of(data):
    """Convert a DEFWPT payload into ``{"name", "lat", "lon"}`` waypoints.

    Incomplete and non-finite entries are skipped.
    """
    fields = (_as_list(data.get(field)) for field in _FIELDS)
    return [
        {"name": name, "lat": float(lat), "lon": float(lon)}
        for name, lat, lon in zip(*fields, strict=False)
        if isinstance(name, str) and _is_coordinate(lat) and _is_coordinate(lon)
    ]


def _without(waypoints, names):
    """Return ``waypoints`` minus the newest entry of each name in ``names``.

    Names can repeat, and BlueSky's navdb deletes the most recently defined one.
    """
    remaining = list(waypoints)
    for name in names:
        for index in range(len(remaining) - 1, -1, -1):
            if remaining[index]["name"] == name:
                del remaining[index]
                break
    return remaining


def on_defwpt_received(data=None, *args, **kwargs):
    """Apply a DEFWPT shared-state action to the sending node's waypoint list.

    When that node is the active one, the complete list is emitted to
    browsers as the ``defwpt`` event.

    Args:
        data (dict): DEFWPT payload, without the shared-state action wrapper.
        *args (Any): Unused.
        **kwargs (Any): Unused.
    """
    proxy = active_proxy()
    if not proxy:
        return

    try:
        sender_id, action = shared_context(proxy)
        if not sender_id or not isinstance(data, dict):
            return

        current = proxy.custom_wpts_by_node.get(sender_id, [])
        if action == DELETE_ACTION:
            waypoints = _without(current, _as_list(data.get(_FIELDS[0])))
        elif action in REPLACE_ACTIONS:
            waypoints = _waypoints_of(data)
        else:
            waypoints = current + _waypoints_of(data)

        # Swapped whole, never mutated: browsers are served this list as is.
        proxy.custom_wpts_by_node[sender_id] = waypoints

        if sender_id == proxy._get_safe_active_node():
            proxy.data_mgr._emit_custom_waypoints()

    except Exception:
        logger.exception("Error processing DEFWPT data")
