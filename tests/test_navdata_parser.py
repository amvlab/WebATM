"""Tests for the offline navdata build step (script/navdata/parse_ourairports.py)."""

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).parent.parent / "script" / "navdata" / "parse_ourairports.py"
_spec = importlib.util.spec_from_file_location("parse_ourairports", _SCRIPT)
parser = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = parser  # dataclasses resolve the module by name
_spec.loader.exec_module(parser)

AIRPORTS_CSV = """\
"ident","type","name","latitude_deg","longitude_deg","municipality","iata_code"
"LSZH","large_airport","Zürich Airport",47.458056,8.548056,"Zurich","ZRH"
"5J2","seaplane_base","Siltcoos Lake Seaplane Base",43.889167,-124.10139,"Florence",
"XHEL","heliport","City Heliport",47.4,8.5,"Zurich",
"XOLD","closed","Old Field",47.0,8.0,"",
"XBAD","small_airport","No Position",,,"",
"""

RUNWAYS_HEADER = (
    '"airport_ident","length_ft","width_ft","closed","le_ident",'
    '"le_latitude_deg","le_longitude_deg","he_ident","he_latitude_deg",'
    '"he_longitude_deg"\n'
)
# LSZH 16/34 (real geometry, 3700 m) and the Siltcoos Lake water runway as
# published by OurAirports: the low-end longitude lost its minus sign.
RUNWAYS_CSV = RUNWAYS_HEADER + (
    '"LSZH",12139,197,0,"16",47.4758,8.5360,"34",47.4457,8.5571\n'
    '"5J2",5000,1000,0,"13W",43.8922,124.1069,"31W",43.881,-124.096\n'
    '"LSZH",8202,197,1,"10",47.4589,8.5374,"28",47.4566,8.5704\n'
)


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


class TestPlausibleRunwayGeometry:
    def test_real_runway_is_plausible(self):
        assert parser.plausible_runway_geometry(
            47.4758, 8.5360, 47.4457, 8.5571, 3700.0
        )

    def test_sign_flipped_longitude_is_rejected(self):
        assert not parser.plausible_runway_geometry(
            43.8922, 124.1069, 43.881, -124.096, 1524.0
        )

    def test_far_longer_than_declared_is_rejected(self):
        # ~9.5 km between thresholds of a runway declared as 747 m.
        assert not parser.plausible_runway_geometry(0.0, 0.0, 0.0, 0.0853, 747.0)

    def test_modest_mismatch_with_declared_is_kept(self):
        # Declared lengths are often rough; only gross disagreement is dropped.
        assert parser.plausible_runway_geometry(0.0, 0.0, 0.0, 0.027, 1500.0)

    @pytest.mark.parametrize("declared_m", [0.0, -100.0])
    def test_unknown_declared_length_uses_absolute_limit(self, declared_m):
        assert parser.plausible_runway_geometry(0.0, 0.0, 0.0, 0.1, declared_m)
        assert not parser.plausible_runway_geometry(0.0, 0.0, 0.0, 0.67, declared_m)


class TestParseRunways:
    def test_mistyped_runway_gets_no_polygon_but_keeps_its_length(self, tmp_path):
        by_airport = parser.parse_runways(_write(tmp_path, "runways.csv", RUNWAYS_CSV))
        assert by_airport["5J2"]["runways"] == []
        assert by_airport["5J2"]["longest_m"] == pytest.approx(1524.0)

    def test_valid_runway_kept_and_closed_runway_skipped(self, tmp_path):
        by_airport = parser.parse_runways(_write(tmp_path, "runways.csv", RUNWAYS_CSV))
        assert [r.ident for r in by_airport["LSZH"]["runways"]] == ["16/34"]
        assert by_airport["LSZH"]["longest_m"] == pytest.approx(12139 * 0.3048)


class TestRunwayPolygon:
    def test_ring_is_closed_rectangle_of_the_runway_width(self):
        rwy = parser.Runway("09/27", 0.0, 0.0, 0.0, 0.02, 60.0)
        (ring,) = parser.runway_polygon(rwy)
        assert len(ring) == 5 and ring[0] == ring[-1]
        lats = [lat for _lon, lat in ring]
        assert (max(lats) - min(lats)) * 111320.0 == pytest.approx(60.0)

    def test_zero_length_runway_has_no_polygon(self):
        assert (
            parser.runway_polygon(parser.Runway("H1", 1.0, 2.0, 1.0, 2.0, 30.0)) is None
        )

    @pytest.mark.parametrize(
        ("end", "expected"),
        [((0.0, 0.02), 0.0), ((0.02, 0.0), -90.0), ((0.02, 0.02), -45.0)],
    )
    def test_label_rotation_reads_along_the_runway(self, end, expected):
        rwy = parser.Runway("x", 0.0, 0.0, end[0], end[1], 30.0)
        assert parser.runway_label_rotation(rwy) == pytest.approx(expected, abs=0.1)


class TestMain:
    def test_builds_layers_and_search_index(self, tmp_path):
        out = tmp_path / "build"
        rc = parser.main(
            [
                "--airports",
                str(_write(tmp_path, "airports.csv", AIRPORTS_CSV)),
                "--runways",
                str(_write(tmp_path, "runways.csv", RUNWAYS_CSV)),
                "--out-dir",
                str(out),
            ]
        )
        assert rc == 0

        def features(name):
            return json.loads((out / name).read_text(encoding="utf-8"))["features"]

        airports = features("airports.geojson")
        assert [f["properties"]["ident"] for f in airports] == ["LSZH", "5J2"]
        # The declutter bakes a minzoom in and strips its transient sort key.
        assert all("minzoom" in f["tippecanoe"] and "_sort" not in f for f in airports)
        assert [f["properties"]["ident"] for f in features("heliports.geojson")] == [
            "XHEL"
        ]
        runways = features("runways.geojson")
        assert [
            (f["properties"]["airport"], f["properties"]["ident"]) for f in runways
        ] == [("LSZH", "16/34")]

        conn = sqlite3.connect(out / "navdata.sqlite")
        try:
            rows = conn.execute(
                "SELECT n.ident FROM navaids_fts JOIN navaids n "
                "ON n.id = navaids_fts.rowid WHERE navaids_fts MATCH ?",
                ('"zurich"*',),
            ).fetchall()
        finally:
            conn.close()
        assert sorted(r[0] for r in rows) == ["LSZH", "XHEL"]

    def test_missing_input_is_an_error(self, tmp_path, capsys):
        rc = parser.main(["--airports", str(tmp_path / "nope.csv")])
        assert rc == 1
        assert "not found" in capsys.readouterr().err
