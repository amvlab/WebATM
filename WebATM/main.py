"""Start the WebATM web server and manage its lifecycle."""

from .app import create_app
from .logger import get_logger
from .utils import env_str

logger = get_logger()


def create_configured_app(bluesky_host=None):
    """Create the app with the default BlueSky server IP set on the proxy.

    Shared bootstrap for every entry point (:func:`start_WebATM` and the
    gunicorn WSGI scripts). The proxy is only configured, not connected.

    Args:
        bluesky_host (str | None): BlueSky server hostname/IP. Falls back to
            the ``BLUESKY_SERVER_HOST`` environment variable, then
            ``"localhost"``.

    Returns:
        tuple: The ``(app, socketio)`` pair from :func:`WebATM.app.create_app`.
    """
    bluesky_host = bluesky_host or env_str("BLUESKY_SERVER_HOST", "localhost")
    app, socketio = create_app()
    app.bluesky_proxy.server_ip = bluesky_host
    logger.info(f"Default BlueSky server IP set to: {bluesky_host}")
    return app, socketio


def web_bind_address(default_host="localhost", default_port=8082):
    """Resolve the web server bind address from the environment.

    Args:
        default_host (str): Host used when ``WEB_HOST`` is unset or blank.
        default_port (int): Port used when ``WEB_PORT`` is unset or blank.

    Returns:
        tuple[str, int]: The ``(host, port)`` to bind.
    """
    web_port = int(env_str("WEB_PORT", str(default_port)))
    return env_str("WEB_HOST", default_host), web_port


def start_WebATM(hostname=None, port=8082, debug=False):
    """Run the WebATM dev server until it exits, then stop the proxy client.

    Args:
        hostname (str | None): Default BlueSky server hostname/IP (see
            :func:`create_configured_app`).
        port (int): Web server port; the ``WEB_PORT`` environment variable
            takes precedence. The bind host comes from ``WEB_HOST`` (default
            ``"localhost"``).
        debug (bool): Whether to run the Socket.IO server in debug mode.
    """
    web_host, web_port = web_bind_address(default_port=port)

    app, socketio = create_configured_app(hostname)
    logger.info("Ready - Connect to BlueSky server via WebATM")

    try:
        logger.info(f"Starting WebATM on http://{web_host}:{web_port}")
        socketio.run(
            app,
            host=web_host,
            port=web_port,
            debug=debug,
            use_reloader=False,
            allow_unsafe_werkzeug=True,
        )
    finally:
        logger.info("Shutting down WebATM...")
        app.bluesky_proxy.stop_client("shutdown")
        logger.info("Shutdown complete")


if __name__ == "__main__":
    start_WebATM()
