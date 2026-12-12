"""Tests for WebATM.utils (JSON serialization and time helpers)."""

import json
import struct

import numpy as np

from WebATM.utils import (
    empty_sim_data,
    empty_traffic_data,
    i2txt,
    id2str,
    make_json_serializable,
    safe_decode,
    tim2txt,
)


class TestI2txt:
    def test_pads_with_leading_zeros(self):
        assert i2txt(5, 3) == "005"

    def test_no_padding_when_already_wide(self):
        assert i2txt(123, 3) == "123"

    def test_value_wider_than_width_is_not_truncated(self):
        assert i2txt(12345, 3) == "12345"

    def test_zero(self):
        assert i2txt(0, 2) == "00"


class TestTim2txt:
    def test_zero_time(self):
        assert tim2txt(0) == "00:00:00.00"

    def test_hours_minutes_seconds_and_hundredths(self):
        # 1h 1m 1.5s -> hundredths = 50
        assert tim2txt(3661.5) == "01:01:01.50"

    def test_hundredths_truncated_not_rounded(self):
        # 0.999s -> int(0.999 * 100) == 99
        assert tim2txt(0.999) == "00:00:00.99"

    def test_returns_string(self):
        assert isinstance(tim2txt(42.0), str)


class TestMakeJsonSerializable:
    def test_numpy_array_becomes_list(self):
        arr = np.array([1, 2, 3])
        assert make_json_serializable(arr) == [1, 2, 3]

    def test_numpy_integer_becomes_int(self):
        result = make_json_serializable(np.int64(7))
        assert result == 7
        assert isinstance(result, int)

    def test_numpy_float_becomes_float(self):
        result = make_json_serializable(np.float64(3.5))
        assert result == 3.5
        assert isinstance(result, float)

    def test_bytes_keys_in_dict_are_decoded(self):
        obj = {b"alpha": 1, b"beta": 2}
        assert make_json_serializable(obj) == {"alpha": 1, "beta": 2}

    def test_nested_structures(self):
        obj = {b"items": [np.int64(1), {b"x": np.float64(2.0)}]}
        assert make_json_serializable(obj) == {"items": [1, {"x": 2.0}]}

    def test_tuple_becomes_list(self):
        assert make_json_serializable((1, 2, 3)) == [1, 2, 3]

    def test_object_with_dict_is_recursively_serialized(self):
        class Thing:
            def __init__(self):
                self.value = np.int64(9)

        assert make_json_serializable(Thing()) == {"value": 9}

    def test_passthrough_primitives(self):
        assert make_json_serializable("hello") == "hello"
        assert make_json_serializable(42) == 42

    def test_nan_and_inf_become_none(self):
        # json.dumps writes NaN/Infinity as bare tokens that are invalid JSON,
        # which made browsers drop the Socket.IO connection on every ACDATA
        # frame once one aircraft carried a NaN value.
        assert make_json_serializable(float("nan")) is None
        assert make_json_serializable(float("inf")) is None
        assert make_json_serializable(np.float64("nan")) is None

    def test_nan_in_numpy_array_becomes_none(self):
        arr = np.array([1.0, np.nan, np.inf, 4.0])
        assert make_json_serializable(arr) == [1.0, None, None, 4.0]

    def test_all_finite_float_array_fast_path(self):
        arr = np.array([1.5, 2.5])
        assert make_json_serializable(arr) == [1.5, 2.5]

    def test_nan_in_msgpack_numpy_dict_becomes_none(self):
        raw = np.array([52.3, np.nan], dtype=np.float64)
        obj = {
            b"numpy": True,
            b"data": raw.tobytes(),
            b"type": b"float64",
            b"shape": (2,),
        }
        assert make_json_serializable(obj) == [52.3, None]

    def test_nan_in_nested_structures_becomes_none(self):
        obj = {"alt": [30000.0, float("nan")], "spd": float("inf")}
        assert make_json_serializable(obj) == {"alt": [30000.0, None], "spd": None}
        assert make_json_serializable(None) is None

    def test_bluesky_serialized_numpy_double_array(self):
        data_bytes = struct.pack("<3d", 1.0, 2.0, 3.0)
        obj = {
            b"numpy": True,
            b"data": data_bytes,
            b"type": "<f8",
            b"shape": [3],
        }
        assert make_json_serializable(obj) == [1.0, 2.0, 3.0]

    def test_bluesky_serialized_numpy_int_array(self):
        data_bytes = struct.pack("<2i", 10, 20)
        obj = {
            b"numpy": True,
            b"data": data_bytes,
            b"type": "<i4",
            b"shape": [2],
        }
        assert make_json_serializable(obj) == [10, 20]

    def test_bluesky_serialized_numpy_type_as_bytes(self):
        data_bytes = struct.pack("<1d", 4.5)
        obj = {
            b"numpy": True,
            b"data": data_bytes,
            b"type": b"<f8",
            b"shape": [1],
        }
        assert make_json_serializable(obj) == [4.5]

    def test_bluesky_serialized_numpy_multidim_shape(self):
        data_bytes = struct.pack("<4d", 1.0, 2.0, 3.0, 4.0)
        obj = {
            b"numpy": True,
            b"data": data_bytes,
            b"type": "<f8",
            b"shape": [2, 2],
        }
        # The deserializer flattens to a single list of values.
        assert make_json_serializable(obj) == [1.0, 2.0, 3.0, 4.0]

    def test_bluesky_serialized_numpy_half_float_array(self):
        arr = np.array([1.5, 2.5], dtype=np.float16)
        obj = {
            b"numpy": True,
            b"data": arr.tobytes(),
            b"type": arr.dtype.str,  # "<f2"
            b"shape": [2],
        }
        assert make_json_serializable(obj) == [1.5, 2.5]

    def test_bluesky_serialized_numpy_uint64_array(self):
        arr = np.array([1, 2, 3], dtype=np.uint64)
        obj = {
            b"numpy": True,
            b"data": arr.tobytes(),
            b"type": arr.dtype.str,  # "<u8"
            b"shape": [3],
        }
        assert make_json_serializable(obj) == [1, 2, 3]

    def test_bluesky_serialized_numpy_string_array(self):
        arr = np.array(["KL01", "KL02"])
        obj = {
            b"numpy": True,
            b"data": arr.tobytes(),
            b"type": arr.dtype.str,  # "<U4"
            b"shape": [2],
        }
        assert make_json_serializable(obj) == ["KL01", "KL02"]

    def test_bluesky_serialized_invalid_dtype_falls_back_to_hex(self):
        data_bytes = b"\x01\x02\x03\x04"
        obj = {
            b"numpy": True,
            b"data": data_bytes,
            b"type": "not-a-dtype",
            b"shape": [2],
        }
        assert make_json_serializable(obj) == data_bytes.hex()

    def test_bluesky_serialized_truncated_buffer_falls_back_to_hex(self):
        data_bytes = b"\x01\x02\x03"  # not a multiple of 8 bytes
        obj = {
            b"numpy": True,
            b"data": data_bytes,
            b"type": "<f8",
            b"shape": [1],
        }
        assert make_json_serializable(obj) == data_bytes.hex()

    def test_plain_dict_without_all_numpy_keys_is_treated_normally(self):
        # Has b"numpy" but is missing b"data"/b"type"/b"shape": normal dict path.
        obj = {b"numpy": True, b"other": 1}
        assert make_json_serializable(obj) == {"numpy": True, "other": 1}


class TestId2str:
    def test_bytes_become_hex(self):
        assert id2str(b"\x01\x02") == "0102"

    def test_none_stays_none(self):
        assert id2str(None) is None

    def test_string_passes_through(self):
        assert id2str("abcd") == "abcd"


class TestSafeDecode:
    def test_printable_ascii_bytes_decode(self):
        assert safe_decode(b"HELLO") == "HELLO"

    def test_non_utf8_bytes_become_uppercase_hex(self):
        assert safe_decode(b"\x80\xff") == "80FF"

    def test_non_printable_utf8_bytes_become_uppercase_hex(self):
        assert safe_decode(b"\x01\x02") == "0102"

    def test_non_bytes_input_is_stringified(self):
        assert safe_decode("already") == "already"
        assert safe_decode(123) == "123"


class TestMakeJsonSerializableNonJsonLeaves:
    """Leaf types json.dumps rejects must never survive serialization.

    One such value anywhere in a payload makes json.dumps raise inside
    Socket.IO and drops the whole packet — the same failure class as the
    NaN incident documented in ``_finite_list``.
    """

    def test_bytes_value_is_decoded(self):
        out = make_json_serializable({"text": b"KL204"})
        assert out == {"text": "KL204"}
        json.dumps(out)

    def test_undecodable_bytes_value_becomes_hex(self):
        out = make_json_serializable({"sender": b"\x80\xff"})
        assert out == {"sender": "80FF"}
        json.dumps(out)

    def test_bytearray_value_is_decoded(self):
        assert make_json_serializable(bytearray(b"abc")) == "abc"

    def test_bytes_nested_in_lists_and_dicts(self):
        out = make_json_serializable({"items": [b"a", {"b": b"\x01"}]})
        assert out == {"items": ["a", {"b": "01"}]}
        json.dumps(out)

    def test_undecodable_bytes_key_becomes_hex(self):
        out = make_json_serializable({b"\x80\xff": 1})
        assert out == {"80FF": 1}
        json.dumps(out)

    def test_numpy_bool_scalar_becomes_python_bool(self):
        out = make_json_serializable({"inconf": np.bool_(True)})
        assert out == {"inconf": True}
        assert type(out["inconf"]) is bool
        json.dumps(out)

    def test_numpy_str_scalar_becomes_python_str(self):
        out = make_json_serializable(np.str_("AC1"))
        assert out == "AC1"
        assert type(out) is str

    def test_numpy_bytes_scalar_is_decoded(self):
        assert make_json_serializable(np.bytes_(b"AC1")) == "AC1"

    def test_numpy_float32_nan_scalar_becomes_none(self):
        assert make_json_serializable(np.float32("nan")) is None

    def test_numpy_integer_scalar_still_becomes_int(self):
        out = make_json_serializable(np.uint8(7))
        assert out == 7
        assert type(out) is int


class TestEmptyTrafficData:
    def test_all_arrays_empty_and_counters_zero(self):
        payload = empty_traffic_data()
        for field in (
            "id",
            "lat",
            "lon",
            "alt",
            "actype",
            "tas",
            "trk",
            "vs",
            "inconf",
            "tcpamax",
        ):
            assert payload[field] == []
        for counter in ("nconf_cur", "nconf_tot", "nlos_cur", "nlos_tot"):
            assert payload[counter] == 0

    def test_includes_actype_field(self):
        # actype must be present so the reset and disconnect clear paths emit
        # an identical acdata shape.
        assert "actype" in empty_traffic_data()

    def test_returns_fresh_dict_each_call(self):
        first = empty_traffic_data()
        first["id"].append("AC1")
        assert empty_traffic_data()["id"] == []


class TestEmptySimData:
    def test_same_shape_as_siminfo_handler_payload(self):
        # Must stay in sync with the dict built in
        # WebATM.proxy.handlers.simulation.on_siminfo_received, so clearing
        # emissions and live emissions are interchangeable for browsers.
        payload = empty_sim_data()
        assert set(payload) == {
            "speed",
            "simdt",
            "simt",
            "simutc",
            "ntraf",
            "state",
            "scenname",
            "sender_id",
        }
        assert payload["simt"] == 0.0
        assert payload["state"] == 0
        assert payload["ntraf"] == 0
        assert payload["sender_id"] is None

    def test_default_scenname_empty_and_overridable(self):
        assert empty_sim_data()["scenname"] == ""
        assert empty_sim_data("disconnected")["scenname"] == "disconnected"

    def test_returns_fresh_dict_each_call(self):
        first = empty_sim_data()
        first["simt"] = 99.0
        assert empty_sim_data()["simt"] == 0.0


class TestEnvStr:
    def test_unset_and_blank_use_default(self, monkeypatch):
        from WebATM.utils import env_str

        monkeypatch.delenv("WEBATM_TEST_VAR", raising=False)
        assert env_str("WEBATM_TEST_VAR", "fallback") == "fallback"
        monkeypatch.setenv("WEBATM_TEST_VAR", "  ")
        assert env_str("WEBATM_TEST_VAR", "fallback") == "fallback"

    def test_value_is_stripped(self, monkeypatch):
        from WebATM.utils import env_str

        monkeypatch.setenv("WEBATM_TEST_VAR", " host.example ")
        assert env_str("WEBATM_TEST_VAR", "fallback") == "host.example"
