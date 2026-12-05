"""Write this package's layers to formats that ArcGIS Pro, QGIS and GeoLibre open directly.

| Suffix      | Format       | ArcGIS Pro | QGIS | GeoLibre | Needs           |
|-------------|--------------|------------|------|----------|-----------------|
| ``.geojson``| GeoJSON      | yes        | yes  | yes      | nothing         |
| ``.gpkg``   | GeoPackage   | yes        | yes  | -        | ``.[gis]``      |
| ``.parquet``| GeoParquet   | yes*       | yes  | yes      | ``.[gis]``      |
| ``.fgb``    | FlatGeobuf   | -          | yes  | yes      | ``.[gis]``      |

(*) recent ArcGIS Pro releases read Parquet; use GeoPackage if yours does not.
All coordinates are WGS 84 longitude/latitude (EPSG:4326).
"""
from __future__ import annotations

import json
import math
import pathlib
from typing import Iterable, Mapping, Optional

DRIVERS = {".gpkg": "GPKG", ".fgb": "FlatGeobuf"}


def _clean(v):
    """JSON-safe property values (NaN/NaT -> null, numpy/pandas scalars -> Python)."""
    if v is None:
        return None
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        try:
            v = v.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if hasattr(v, "isoformat"):
        try:
            return v.isoformat()[:10] if str(v) != "NaT" else None
        except ValueError:
            return None
    if str(v) in ("NaT", "nan", "<NA>"):
        return None
    return v


def point_features(records: Iterable[Mapping], lon: str = "lon", lat: str = "lat",
                   id_field: Optional[str] = None) -> dict:
    """Build a GeoJSON FeatureCollection of points from dict-like records."""
    feats = []
    for i, r in enumerate(records):
        x, y = _clean(r.get(lon)), _clean(r.get(lat))
        if x is None or y is None:
            continue
        props = {k: _clean(v) for k, v in r.items() if k not in (lon, lat)}
        fid = props.get(id_field) if id_field else i
        feats.append({"type": "Feature", "id": fid,
                      "geometry": {"type": "Point", "coordinates": [float(x), float(y)]},
                      "properties": props})
    return {"type": "FeatureCollection", "features": feats}


def to_geodataframe(fc: dict):
    try:
        import geopandas as gpd
    except ImportError as exc:  # pragma: no cover
        raise ImportError('This format needs GeoPandas: pip install ".[gis]"') from exc
    return gpd.GeoDataFrame.from_features(fc["features"], crs="EPSG:4326")


def export(fc: dict, path, layer: Optional[str] = None) -> pathlib.Path:
    """Write a FeatureCollection; the format follows the file suffix."""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower()
    if suffix in (".geojson", ".json"):
        path.write_text(json.dumps(fc, indent=1, default=str))
    elif suffix == ".parquet":
        to_geodataframe(fc).to_parquet(path)
    elif suffix in DRIVERS:
        kw = {"layer": layer or path.stem} if suffix == ".gpkg" else {}
        to_geodataframe(fc).to_file(path, driver=DRIVERS[suffix], **kw)
    else:
        raise ValueError(f"Unsupported format '{suffix}'; use .geojson, .gpkg, .parquet or .fgb")
    return path
