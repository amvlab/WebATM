"""Handle BlueSky stack-command events (STACK, STACKCMDS).

STACKCMDS carries a node's command dictionary, cached on the proxy and sent
to browsers as ``cmddict`` so the web console can validate and autocomplete.
STACK carries command lines the simulation did not recognize and forwards as
GUI commands (typically PAN/ZOOM lines in scenario files); they go to
browsers as ``stack_command`` events and are never sent back to the server,
which would loop.

Both are per-node, and browsers show the active node only, so messages from
background nodes are dropped.
"""

import time

from ...logger import get_logger
from ...utils import id2str
from ._base import REPLACE_ACTIONS, active_proxy, is_active_node, shared_context

logger = get_logger()


def on_stackcmds_received(data):
    """Process a BlueSky STACKCMDS event and emit ``cmddict`` to web clients.

    Each node answers a REQUEST with a full Replace of its own dictionary
    (plugins can register extra commands per node). A Replace action rebuilds
    the stored dictionary; other actions merge.

    Args:
        data (dict | bytes | str): Unwrapped STACKCMDS shared-state payload; a
            dict is expected to contain a ``cmddict`` mapping of command names
            to metadata. Other shapes are only logged.
    """
    proxy = active_proxy()
    if not proxy:
        return

    if not isinstance(data, dict):
        logger.debug(f"Ignoring non-dict STACKCMDS payload of type {type(data)}")
        return

    cmddict = data.get("cmddict")
    if not isinstance(cmddict, dict):
        logger.warning(f"STACKCMDS payload without a cmddict mapping: {data.keys()}")
        return

    sender_id, action = shared_context(proxy)
    if not is_active_node(proxy, sender_id):
        logger.debug(f"STACKCMDS from background node {sender_id} ignored")
        return

    # Swap in a fresh dict rather than mutating the published one:
    # initial_data snapshots hold a reference that other threads JSON-encode.
    if action in REPLACE_ACTIONS:
        proxy.cmddict = dict(cmddict)
    else:
        proxy.cmddict = {**proxy.cmddict, **cmddict}
    logger.debug(f"Updated cmddict with {len(cmddict)} commands (action={action})")

    if proxy.socketio and proxy.connected_clients > 0:
        try:
            proxy.socketio.emit("cmddict", {"cmddict": proxy.cmddict})
        except Exception as e:
            logger.error(f"Error emitting cmddict: {e}")


def on_stack_received(data, sender_id=None):
    """Process a BlueSky STACK event carrying sim-forwarded command lines.

    Splits the payload into individual command lines — BlueSky's
    ``stack.forward()`` joins several with semicolons — and forwards each
    non-empty line to browsers. Lines from a background node are dropped, so
    its scenario cannot pan or zoom the map of the node being viewed.

    Args:
        data (str | list | tuple): One command line (possibly
            semicolon-joined), or a sequence of such lines. Other types are
            logged and ignored.
        sender_id (bytes | str | None): Node that forwarded the lines. When
            it or the active node is unknown the lines are accepted.
    """
    proxy = active_proxy()
    if not proxy:
        return

    if not is_active_node(proxy, id2str(sender_id)):
        logger.debug(f"STACK from background node ignored: {data}")
        return

    if isinstance(data, str):
        received = [data]
    elif isinstance(data, (list, tuple)):
        received = list(data)
    else:
        logger.warning(f"Unexpected STACK data format: {type(data)}")
        return

    for cmdline in received:
        if not isinstance(cmdline, str):
            continue
        for line in cmdline.split(";"):
            line = line.strip()
            if line:
                _forward_to_browsers(proxy, line)


def _forward_to_browsers(proxy, cmdline):
    """Emit one sim-forwarded command line to browsers as ``stack_command``.

    The frontend runs it through its CommandHandler as if it had been typed.
    With no browser connected the line is only logged.

    Args:
        proxy (BlueSkyProxy): The active proxy.
        cmdline (str): A single, stripped command line from the server.
    """
    if not (proxy.socketio and proxy.connected_clients > 0):
        logger.debug(f"No browsers connected; dropping forwarded command: {cmdline}")
        return
    try:
        proxy.socketio.emit(
            "stack_command", {"command": cmdline, "timestamp": time.time()}
        )
    except Exception as e:
        logger.error(f"Error forwarding '{cmdline}' to browsers: {e}")
