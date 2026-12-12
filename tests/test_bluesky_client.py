"""Tests for WebATM.bluesky_client.

Covers the pure ID/encoding helpers, the signal/subscriber/stack primitives,
and the parts of :class:`BlueSkyClient` that can be exercised without opening
real ZMQ sockets.
"""

from WebATM.bluesky_client import (
    GROUPID_CLIENT,
    GROUPID_NOGROUP,
    IDLEN,
    BlueSkyClient,
    BlueSkyContext,
    BlueSkySignal,
    BlueSkyStack,
    BlueSkySubscriber,
    asbytestr,
    genid,
    safe_decode,
    seqid2idx,
    seqidx2id,
)


class TestSeqIdConversions:
    def test_seqidx2id_roundtrip(self):
        for idx in range(0, 10):
            assert seqid2idx(seqidx2id(idx)) == idx

    def test_seqidx2id_returns_single_byte(self):
        assert seqidx2id(0) == b"\x80"
        assert seqidx2id(1) == b"\x81"

    def test_seqid2idx_accepts_int(self):
        assert seqid2idx(128) == 0
        assert seqid2idx(130) == 2

    def test_seqid2idx_floor_is_minus_one(self):
        # Anything below 127 clamps to -1.
        assert seqid2idx(0) == -1
        assert seqid2idx(50) == -1


class TestAsbytestr:
    def test_int_input(self):
        assert asbytestr(ord("N")) == b"N"

    def test_str_input(self):
        assert asbytestr("AB") == b"AB"

    def test_bytes_passthrough(self):
        assert asbytestr(b"xy") == b"xy"


class TestGenid:
    def test_length_is_idlen(self):
        assert len(genid(GROUPID_NOGROUP, 1)) == IDLEN

    def test_group_prefix_present(self):
        node_id = genid(GROUPID_NOGROUP, 1)
        assert node_id[0:1] == b"N"

    def test_sequence_suffix(self):
        node_id = genid(GROUPID_NOGROUP, 3)
        assert seqid2idx(node_id[-1]) == 3

    def test_padding_avoids_wildcard(self):
        # Generate many ids; none of the random padding should contain '*'.
        for _ in range(100):
            node_id = genid(GROUPID_NOGROUP, 1)
            assert b"*" not in node_id

    def test_client_group_prefix(self):
        node_id = genid(GROUPID_CLIENT, 1)
        assert node_id[0:1] == b"C"


class TestSafeDecode:
    def test_printable_ascii_bytes(self):
        assert safe_decode(b"HELLO") == "HELLO"

    def test_non_printable_bytes_become_hex(self):
        # 0x01 decodes as utf-8 but is non-printable -> hex representation.
        assert safe_decode(b"\x01\x02") == "0102".upper()

    def test_invalid_utf8_becomes_hex(self):
        assert safe_decode(b"\x80\xff") == "80FF"

    def test_str_passthrough(self):
        assert safe_decode("already") == "already"

    def test_non_bytes_is_stringified(self):
        assert safe_decode(123) == "123"


class TestBlueSkySignal:
    def test_connect_and_emit(self):
        sig = BlueSkySignal("test")
        received = []
        sig.connect(lambda x: received.append(x))
        sig.emit(5)
        assert received == [5]

    def test_connect_is_idempotent(self):
        sig = BlueSkySignal("test")
        calls = []

        def cb(x):
            calls.append(x)

        sig.connect(cb)
        sig.connect(cb)  # duplicate ignored
        sig.emit(1)
        assert calls == [1]

    def test_disconnect(self):
        sig = BlueSkySignal("test")
        calls = []
        cb = lambda x: calls.append(x)  # noqa: E731
        sig.connect(cb)
        sig.disconnect(cb)
        sig.emit(1)
        assert calls == []

    def test_callback_exception_does_not_break_emit(self):
        sig = BlueSkySignal("test")
        survivors = []

        def boom(x):
            raise ValueError("boom")

        sig.connect(boom)
        sig.connect(lambda x: survivors.append(x))
        sig.emit(7)  # should not raise
        assert survivors == [7]

    def test_emit_passes_args_and_kwargs(self):
        sig = BlueSkySignal("test")
        captured = {}
        sig.connect(lambda *a, **k: captured.update({"args": a, "kwargs": k}))
        sig.emit(1, 2, foo="bar")
        assert captured == {"args": (1, 2), "kwargs": {"foo": "bar"}}


class TestBlueSkySubscriber:
    def test_subscribe_and_emit(self):
        sub = BlueSkySubscriber()
        received = []
        sub.subscribe("TOPIC", lambda d: received.append(d))
        sub.emit("TOPIC", "data")
        assert received == ["data"]

    def test_multiple_subscribers_same_topic(self):
        sub = BlueSkySubscriber()
        a, b = [], []
        sub.subscribe("T", a.append)
        sub.subscribe("T", b.append)
        sub.emit("T", 99)
        assert a == [99] and b == [99]

    def test_emit_unknown_topic_is_noop(self):
        sub = BlueSkySubscriber()
        # No subscribers; should simply not raise.
        sub.emit("MISSING", 1)

    def test_subscriber_exception_is_isolated(self):
        sub = BlueSkySubscriber()
        ok = []
        sub.subscribe("T", lambda d: (_ for _ in ()).throw(RuntimeError("x")))
        sub.subscribe("T", ok.append)
        sub.emit("T", "payload")
        assert ok == ["payload"]

    def test_subscriber_exception_traceback_goes_through_logger(self, caplog):
        # The traceback must travel through the WebATM logger (so it reaches
        # configured handlers/log files), not raw stderr via print_exc().
        import logging

        sub = BlueSkySubscriber()

        def boom(data):
            raise RuntimeError("callback exploded")

        sub.subscribe("T", boom)
        with caplog.at_level(logging.WARNING, logger="WebATM.bluesky_client"):
            sub.emit("T", 1)
        record = next(
            r for r in caplog.records if "Error in callback" in r.getMessage()
        )
        assert record.exc_info is not None
        assert "callback exploded" in caplog.text

    def test_subscribe_is_idempotent(self):
        # Subscribing the same callback twice must not double-register it, so
        # emit() invokes it once (mirrors BlueSkySignal.connect's dedup guard).
        sub = BlueSkySubscriber()
        received = []
        sub.subscribe("T", received.append)
        sub.subscribe("T", received.append)
        assert len(sub.subscribers["T"]) == 1
        sub.emit("T", 7)
        assert received == [7]

    def test_distinct_callbacks_still_both_registered(self):
        # The dedup guard is per-callback identity, not per-topic.
        sub = BlueSkySubscriber()
        a, b = [], []
        sub.subscribe("T", a.append)
        sub.subscribe("T", b.append)
        assert len(sub.subscribers["T"]) == 2


class TestBlueSkyStack:
    def test_stack_single_command(self):
        stack = BlueSkyStack()
        stack.stack("CRE KL204")
        assert list(stack.commands()) == ["CRE KL204"]

    def test_stack_splits_on_semicolons(self):
        stack = BlueSkyStack()
        stack.stack("A;B;C")
        assert list(stack.commands()) == ["A", "B", "C"]

    def test_stack_strips_whitespace(self):
        stack = BlueSkyStack()
        stack.stack("  HOLD  ;  OP  ")
        assert list(stack.commands()) == ["HOLD", "OP"]

    def test_empty_command_is_ignored(self):
        stack = BlueSkyStack()
        stack.stack("")
        stack.stack("   ")
        assert list(stack.commands()) == []

    def test_commands_drains_the_stack(self):
        stack = BlueSkyStack()
        stack.stack("ONE")
        list(stack.commands())
        assert list(stack.commands()) == []

    def test_sender_id_tracked(self):
        stack = BlueSkyStack()
        stack.stack("CMD", sender_id=b"abc")
        list(stack.commands())
        assert stack.sender_id is None  # reset after draining

    def test_multiple_stack_calls_accumulate(self):
        stack = BlueSkyStack()
        stack.stack("A")
        stack.stack("B")
        assert list(stack.commands()) == ["A", "B"]


class TestBlueSkyContext:
    def test_action_constants(self):
        ctx = BlueSkyContext()
        assert ctx.Reset == "RESET"
        assert ctx.ActChange == "ACTCHANGE"

    def test_defaults(self):
        ctx = BlueSkyContext()
        assert ctx.action is None
        assert ctx.sender_id is None


class TestBlueSkyClientConstruction:
    def test_node_id_length_and_group(self):
        client = BlueSkyClient()
        assert len(client.node_id) == IDLEN
        assert client.node_id[0:1] == b"C"  # GROUPID_CLIENT

    def test_server_id_derived_from_node_id(self):
        client = BlueSkyClient()
        assert client.server_id == client.node_id[:-1] + seqidx2id(0)

    def test_starts_disconnected(self):
        client = BlueSkyClient()
        assert client.connected is False
        assert client.running is False
        assert client.act_id is None

    def test_signals_exist(self):
        client = BlueSkyClient()
        for name in (
            "node_added",
            "node_removed",
            "server_added",
            "server_removed",
            "actnode_changed",
        ):
            assert isinstance(getattr(client, name), BlueSkySignal)

    def test_send_when_not_running_returns_false(self):
        client = BlueSkyClient()
        # No socket / not running -> graceful False.
        assert client.send("STACK", "CRE KL204") is False

    def test_delnode_targets_owning_server(self, monkeypatch):
        """DELNODE must carry the raw node id and be addressed to the server
        that spawned the node (same group, sequence index 0)."""
        client = BlueSkyClient()
        sent = []
        monkeypatch.setattr(
            client,
            "send",
            lambda topic, data="", to_group="": sent.append((topic, data, to_group)),
        )
        node_id = b"\x01\x02\x03\x04\x82"

        client.delnode(node_id)

        assert sent == [("DELNODE", node_id, b"\x01\x02\x03\x04" + seqidx2id(0))]

    def test_update_when_not_connected_returns_false(self):
        client = BlueSkyClient()
        assert client.update() is False

    def test_actnode_with_unknown_node_returns_none(self):
        client = BlueSkyClient()
        assert client.actnode(b"unknown") is None

    def test_actnode_selects_known_node(self):
        client = BlueSkyClient()
        node = b"S\x01\x02\x03\x81"
        client.nodes.add(node)
        captured = []
        client.actnode_changed.connect(captured.append)
        assert client.actnode(node) == node
        assert client.act_id == node
        assert captured == [node]

    def test_close_is_safe_without_connection(self):
        client = BlueSkyClient()
        # Closing a never-connected client should clear state without error.
        client.close()
        assert client.act_id is None
        assert client.nodes == set()


class TestDataMessageDispatch:
    """_process_data_message decodes [to_group + topic + from_group, payload]
    frames and dispatches them to subscribers with the right calling
    convention per topic."""

    @staticmethod
    def _frame(topic, data, sender=b"NODE\x81"):
        import msgpack

        header = b"*" * IDLEN + topic.encode() + sender
        return [header, msgpack.packb(data, use_bin_type=True)]

    def test_siminfo_dispatches_seven_fields_with_header_sender(self):
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "SIMINFO", lambda *args, sender_id=None: received.append((args, sender_id))
        )

        payload = [1.0, 0.05, 12.0, "utc", 3, 1, "demo"]
        client._process_data_message(self._frame("SIMINFO", payload))

        assert received == [((1.0, 0.05, 12.0, "utc", 3, 1, "demo"), b"NODE\x81")]

    def test_siminfo_extra_fields_from_newer_server_are_sliced_off(self):
        # A server that appends SIMINFO fields must not break a handler with
        # the exact seven-parameter signature (TypeError on every frame would
        # freeze the header clock): only the seven known fields are passed on.
        client = BlueSkyClient()
        received = []

        def strict_handler(
            speed, simdt, simt, simutc, ntraf, state, scenname, sender_id=None
        ):
            received.append((speed, scenname, sender_id))

        client.subscriber.subscribe("SIMINFO", strict_handler)

        payload = [1.0, 0.05, 12.0, "utc", 3, 1, "demo", "future-field"]
        client._process_data_message(self._frame("SIMINFO", payload))

        assert received == [(1.0, "demo", b"NODE\x81")]

    def test_siminfo_short_payload_is_dropped(self):
        # Fewer than seven fields cannot satisfy the handler signature; the
        # frame is dropped instead of being misdispatched generically.
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "SIMINFO", lambda *a, **kw: received.append((a, kw))
        )

        client._process_data_message(self._frame("SIMINFO", [1.0, 0.05]))

        assert received == []

    def test_reset_threads_sender_from_header(self):
        # RESET must carry WHICH node reset: the sender comes from the message
        # header, not from the shared context (which still holds the sender of
        # the last shared-state message — usually the active node).
        client = BlueSkyClient()
        client.context.sender_id = b"STALE"
        received = []
        client.subscriber.subscribe(
            "RESET", lambda data=None, sender_id=None: received.append(sender_id)
        )

        client._process_data_message(self._frame("RESET", "", sender=b"NODE\x82"))

        assert received == [b"NODE\x82"]
        assert client.context.sender_id == b"NODE\x82"
        assert client.context.action == client.context.Reset

    def test_stack_threads_sender_from_header(self):
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "STACK", lambda data, sender_id=None: received.append((data, sender_id))
        )

        client._process_data_message(
            self._frame("STACK", "PAN EHAM;ZOOM 2", sender=b"NODE\x82")
        )

        assert received == [("PAN EHAM;ZOOM 2", b"NODE\x82")]

    def test_acdata_shared_state_unwraps_and_keeps_wire_action(self):
        # ACDATA arrives as [action, data]; the handler gets the unwrapped
        # dict and the context records the raw wire action and header sender.
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe("ACDATA", lambda data: received.append(data))

        traffic = {"id": ["AC1"], "lat": [52.0]}
        client._process_data_message(self._frame("ACDATA", [b"R", traffic]))

        assert received == [traffic]
        assert client.context.action == b"R"
        assert client.context.sender_id == b"NODE\x81"

    def test_generic_topic_dict_dispatches_as_kwargs(self):
        # Event topics with dict payloads (e.g. SHOWDIALOG's
        # dict(dialog='OPENFILE')) are splatted as keyword arguments, matching
        # BlueSky's own client convention.
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "SHOWDIALOG", lambda *a, **kw: received.append((a, kw))
        )

        client._process_data_message(self._frame("SHOWDIALOG", {"dialog": "OPENFILE"}))

        assert received == [((), {"dialog": "OPENFILE"})]

    def test_stackcmds_shared_state_unwraps(self):
        # STACKCMDS is a BlueSky StatePublisher: the wire payload is
        # [action, {'cmddict': ...}] and the handler gets the unwrapped dict.
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe("STACKCMDS", lambda data: received.append(data))

        payload = {"cmddict": {"CRE": "acid,type"}}
        client._process_data_message(self._frame("STACKCMDS", [b"R", payload]))

        assert received == [payload]
        assert client.context.action == b"R"

    def test_trails_shared_state_unwraps(self):
        # TRAILS extends line segments each tick as [b'E', {...}]; the handler
        # must see the segment dict, not the action byte.
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "TRAILS", lambda data: received.append((client.context.action, data))
        )

        segments = {"traillat0": [52.0], "traillon0": [4.0]}
        client._process_data_message(self._frame("TRAILS", [b"E", segments]))

        assert received == [(b"E", segments)]

    def test_defwpt_collected_pairs_dispatch_each(self):
        # DEFWPT's publisher is created with collect=True (like POLY), so one
        # message can carry several (action, data) pairs.
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "DEFWPT", lambda data: received.append((client.context.action, data))
        )

        add = {"custwplbl": "WPT1", "custwplat": [52.0], "custwplon": [4.0]}
        delete = {"custwplbl": "WPT2"}
        client._process_data_message(self._frame("DEFWPT", [b"E", add, b"D", delete]))

        assert received == [(b"E", add), (b"D", delete)]

    def test_poly_single_action_sets_context_and_unwraps(self):
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "POLY", lambda data: received.append((client.context.action, data))
        )

        payload = {"polys": {"A1": {"shape": "POLY"}}}
        client._process_data_message(self._frame("POLY", [b"U", payload]))

        assert received == [(b"U", payload)]
        assert client.context.sender_id == b"NODE\x81"

    def test_echo_list_payload_gets_sender_from_header(self):
        # BlueSky sends ECHO as [text, flags]; the header sender must be
        # appended so the handler knows which node answered.
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "ECHO",
            lambda text, flags, sender_id: received.append((text, flags, sender_id)),
        )

        client._process_data_message(self._frame("ECHO", ["Roger", 4]))

        assert received == [("Roger", 4, b"NODE\x81")]

    def test_echo_dict_payload_prefers_its_own_sender(self):
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "ECHO",
            lambda text, flags, sender_id: received.append((text, flags, sender_id)),
        )

        client._process_data_message(
            self._frame("ECHO", {"text": "hi", "flags": 1, "sender_id": "n2"})
        )

        assert received == [("hi", 1, "n2")]

    def test_echo_bare_string_payload_gets_defaults(self):
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "ECHO",
            lambda text, flags, sender_id: received.append((text, flags, sender_id)),
        )

        client._process_data_message(self._frame("ECHO", "plain"))

        assert received == [("plain", 0, b"NODE\x81")]

    def test_echo_oversized_payload_still_delivers(self):
        # A payload with more than three items used to be splatted straight
        # into the handler, raising TypeError inside the subscriber and
        # silently dropping the echo. Extra items are now ignored.
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "ECHO",
            lambda text, flags, sender_id: received.append((text, flags, sender_id)),
        )

        client._process_data_message(self._frame("ECHO", ["msg", 2, "n3", "extra"]))

        assert received == [("msg", 2, "n3")]

    def test_poly_collected_multi_action_dispatches_each_pair(self):
        # The POLY publisher collects actions between send ticks, so one
        # message can carry several (action, payload) pairs — e.g. an update
        # and a delete from the same scenario line. Each pair must be
        # dispatched with its own context action.
        client = BlueSkyClient()
        received = []
        client.subscriber.subscribe(
            "POLY", lambda data: received.append((client.context.action, data))
        )

        update = {"polys": {"A1": {"shape": "POLY"}}}
        delete = {"polys": ["A2"]}
        client._process_data_message(self._frame("POLY", [b"U", update, b"D", delete]))

        assert received == [(b"U", update), (b"D", delete)]


class TestNodeDiscovery:
    """_process_subscription_message turns raw (un)subscribe frames into node
    discovery, which triggers exactly one REQUEST for the shared states."""

    @staticmethod
    def _subscribe_frame(sender):
        from WebATM.bluesky_client import MSG_SUBSCRIBE

        return [bytes([MSG_SUBSCRIBE]) + sender]

    def test_new_node_requests_shared_state_once(self, monkeypatch):
        # Each REQUEST broadcast makes every node re-send its POLY shapes and
        # the full STACKCMDS command dictionary, so a duplicate send doubles
        # that traffic for no benefit.
        client = BlueSkyClient()
        sent = []
        monkeypatch.setattr(
            client,
            "send",
            lambda topic, data="", to_group="": sent.append((topic, data, to_group)),
        )
        node = b"S\x01\x02\x03\x81"

        client._process_subscription_message(self._subscribe_frame(node))

        assert node in client.nodes
        assert sent == [("REQUEST", ["POLY", "STACKCMDS"], "")]

    def test_rediscovered_node_is_not_reannounced(self, monkeypatch):
        client = BlueSkyClient()
        sent = []
        monkeypatch.setattr(client, "send", lambda *a, **k: sent.append(a))
        node = b"S\x01\x02\x03\x81"

        client._process_subscription_message(self._subscribe_frame(node))
        client._process_subscription_message(self._subscribe_frame(node))

        assert len(sent) == 1
