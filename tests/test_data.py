import json

from conftest import make_block
from shapely.geometry import box

from eixample_map.config import Settings
from eixample_map.data import (
    attach_geometries,
    extract_results,
    fetch_geometries,
    normalize_code,
    parse_census,
)
from eixample_map.diagnostics import Diagnostics
from eixample_map.http import CachedClient


def test_parse_census_deduplicates_and_reports_mismatches(settings: Settings) -> None:
    content = (
        b"codi_illa,districte,nom_districte,barri,nom_barri\n"
        b"1,02,Eixample,01,Test\n"
        b"1,02,Eixample,01,Test\n"
        b"2,02,Eixample,01,Test\n"
        b"3,01,Eixample,01,Test\n"
        b"3,02,Eixample,01,Test\n"
        b"4,01,Altres,01,Test\n"
        b"5,02,Sant Marti,01,Test\n"
    )
    diagnostics = Diagnostics()

    blocks = parse_census(content, settings, diagnostics)

    assert [block.code for block in blocks] == ["00001", "00002", "00003"]
    assert blocks[-1].census_row == 6
    assert diagnostics.metrics["duplicate_census_rows"] == 2
    assert diagnostics.metrics["census_district_mismatches"] == 2
    assert normalize_code("6580") == "06580"


def test_fetch_geometries_merges_portions(settings: Settings) -> None:
    class FakeClient:
        def get_json(self, url, cache_path, source, license_name="CC BY 4.0"):
            return {
                "estat": "OK",
                "resultats": [
                    {
                        "districteId": "2",
                        "porcio": "a",
                        "geometria": box(0, 0, 50, 100).__geo_interface__,
                    },
                    {
                        "districteId": "02",
                        "porcio": "b",
                        "geometria": box(50, 0, 100, 100).__geo_interface__,
                    },
                ],
            }

    diagnostics = Diagnostics()
    blocks = [make_block("1", 50, 50)]
    geometries = fetch_geometries(FakeClient(), settings, blocks, diagnostics)

    assert geometries["00001"].area == 10000
    assert any(issue.code == "merged_portions" for issue in diagnostics.issues)


def test_missing_geometry_is_explicit(settings: Settings) -> None:
    block = make_block("1", 0, 0)
    block.geometry = None
    block.centroid = None
    diagnostics = Diagnostics()

    attach_geometries([block], {}, None, diagnostics)

    assert block.issues == ["Geometria no disponible"]


def test_cache_hit_does_not_use_network(settings: Settings) -> None:
    cache = settings.cache_dir / "sample.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"ok": True}), encoding="utf-8")
    client = CachedClient(settings, Diagnostics())

    payload = client.get_json("https://invalid.test", cache, "Prova")

    assert payload == {"ok": True}
    assert client.metadata["https://invalid.test"]["cache_hit"] is True


def test_invalid_geobcn_response_is_reported() -> None:
    diagnostics = Diagnostics()
    assert extract_results({"estat": "ERROR"}, diagnostics, "test") == []
    assert diagnostics.issues[0].code == "invalid_geobcn_response"
