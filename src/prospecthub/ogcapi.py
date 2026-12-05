"""Read-only OGC API - Features (Part 1: Core) service for this package's layers.

Any client that speaks OGC API - Features can connect to it:

* ArcGIS Pro: Insert > Connections > Server > New OGC API Server, then paste the root URL.
* QGIS: Layer > Add Layer > Add WFS / OGC API - Features Layer, then paste the root URL.
* GeoLibre: use the bundled GeoLibre plugin (``integrations/geolibre``), which reads
  ``/collections/{id}/items`` as GeoJSON.

The service implements the endpoints of Part 1 (landing page, conformance, collections,
collection, items with ``bbox`` / ``limit`` / ``offset`` paging, single item) and returns
GeoJSON in WGS 84 longitude/latitude. It is intentionally small and dependency-light: it
needs only FastAPI and uvicorn (``pip install ".[server]"``).
"""

import math
from typing import Callable, Dict, Optional

CONFORMANCE = [
    "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/core",
    "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/geojson",
    "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/oas30",
]
GEOJSON = "application/geo+json"
CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"


def _coords(geom):
    t, c = geom["type"], geom["coordinates"]
    if t == "Point":
        yield c
    elif t in ("MultiPoint", "LineString"):
        yield from c
    elif t in ("MultiLineString", "Polygon"):
        for part in c:
            yield from part
    elif t == "MultiPolygon":
        for poly in c:
            for ring in poly:
                yield from ring


def feature_bbox(feature) -> Optional[list]:
    if not feature.get("geometry"):
        return None
    xs, ys = zip(*[(p[0], p[1]) for p in _coords(feature["geometry"])])
    return [min(xs), min(ys), max(xs), max(ys)]


def collection_bbox(fc) -> list:
    boxes = [b for b in (feature_bbox(f) for f in fc["features"]) if b]
    if not boxes:
        return [-180.0, -90.0, 180.0, 90.0]
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def _intersects(a, b) -> bool:
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def filter_items(fc, bbox=None, limit=100, offset=0):
    """Apply the Part 1 bbox filter and paging; returns (features, number_matched)."""
    feats = fc["features"]
    if bbox is not None:
        feats = [f for f in feats if (fb := feature_bbox(f)) and _intersects(fb, bbox)]
    return feats[offset: offset + limit], len(feats)


def create_app(collections: Dict[str, dict], title: str, description: str = ""):
    """Build the FastAPI app.

    ``collections`` maps a collection id to a dict with ``title``, ``description`` and
    ``loader``: a zero-argument callable returning a GeoJSON FeatureCollection whose
    features carry an ``id``. Loaders are called on every request, so the service always
    serves current data.
    """
    try:
        from fastapi import FastAPI, HTTPException, Query, Request
        from fastapi.responses import JSONResponse
    except ImportError as exc:  # pragma: no cover
        raise ImportError('The OGC API service needs FastAPI: pip install ".[server]"') from exc

    app = FastAPI(title=title, description=description)

    def base(request: Request) -> str:
        return str(request.base_url).rstrip("/")

    def geo(body):
        return JSONResponse(body, media_type=GEOJSON)

    def describe(cid, meta, root):
        fc = meta["loader"]()
        return {
            "id": cid, "title": meta["title"], "description": meta.get("description", ""),
            "itemType": "feature", "crs": [CRS84],
            "extent": {"spatial": {"bbox": [collection_bbox(fc)], "crs": CRS84}},
            "links": [
                {"href": f"{root}/collections/{cid}", "rel": "self", "type": "application/json"},
                {"href": f"{root}/collections/{cid}/items", "rel": "items", "type": GEOJSON},
            ],
        }

    @app.get("/")
    def landing(request: Request):
        root = base(request)
        return {"title": title, "description": description, "links": [
            {"href": f"{root}/", "rel": "self", "type": "application/json"},
            {"href": f"{root}/openapi.json", "rel": "service-desc",
             "type": "application/vnd.oai.openapi+json;version=3.0"},
            {"href": f"{root}/docs", "rel": "service-doc", "type": "text/html"},
            {"href": f"{root}/conformance", "rel": "conformance", "type": "application/json"},
            {"href": f"{root}/collections", "rel": "data", "type": "application/json"},
        ]}

    @app.get("/conformance")
    def conformance():
        return {"conformsTo": CONFORMANCE}

    @app.get("/collections")
    def list_collections(request: Request):
        root = base(request)
        return {"collections": [describe(c, m, root) for c, m in collections.items()],
                "links": [{"href": f"{root}/collections", "rel": "self", "type": "application/json"}]}

    def get_meta(cid):
        if cid not in collections:
            raise HTTPException(404, f"Unknown collection '{cid}'")
        return collections[cid]

    @app.get("/collections/{cid}")
    def collection(cid: str, request: Request):
        return describe(cid, get_meta(cid), base(request))

    @app.get("/collections/{cid}/items")
    def items(cid: str, request: Request, bbox: Optional[str] = None,
              limit: int = Query(100, ge=1, le=10000), offset: int = Query(0, ge=0)):
        fc = get_meta(cid)["loader"]()
        box = None
        if bbox:
            try:
                box = [float(v) for v in bbox.split(",")]
            except ValueError:
                raise HTTPException(400, "bbox must be four comma-separated numbers")
            if len(box) != 4 or not all(math.isfinite(v) for v in box):
                raise HTTPException(400, "bbox must be minx,miny,maxx,maxy")
        page, matched = filter_items(fc, box, limit, offset)
        root = f"{base(request)}/collections/{cid}/items"
        q = f"&bbox={bbox}" if bbox else ""
        links = [{"href": f"{root}?limit={limit}&offset={offset}{q}", "rel": "self", "type": GEOJSON}]
        if offset + limit < matched:
            links.append({"href": f"{root}?limit={limit}&offset={offset + limit}{q}",
                          "rel": "next", "type": GEOJSON})
        return geo({"type": "FeatureCollection", "features": page, "numberMatched": matched,
                    "numberReturned": len(page), "links": links})

    @app.get("/collections/{cid}/items/{fid}")
    def item(cid: str, fid: str, request: Request):
        fc = get_meta(cid)["loader"]()
        for f in fc["features"]:
            if str(f.get("id")) == fid:
                out = dict(f)
                out["links"] = [{"href": f"{base(request)}/collections/{cid}/items/{fid}",
                                 "rel": "self", "type": GEOJSON}]
                return geo(out)
        raise HTTPException(404, f"Feature '{fid}' not found")

    return app


def serve(app, host: str = "127.0.0.1", port: int = 8080):  # pragma: no cover
    import uvicorn
    uvicorn.run(app, host=host, port=port)
