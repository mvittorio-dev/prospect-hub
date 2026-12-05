"""Prospects as a map layer for ArcGIS Pro, QGIS and GeoLibre (reads the app database).

Uses ``DATABASE_URL`` unless a URL is passed. Inside ArcGIS Pro or QGIS this lets the
plug-ins build the layer directly from the database; over the network, prefer the
authenticated OGC API service at ``/ogc``.
"""
from __future__ import annotations

LAYERS = [{"id": "prospects", "title": "Exploration prospects", "geometry": "POINT"}]


def build_layer(layer_id: str = "prospects", database_url: str | None = None) -> dict:
    if layer_id != "prospects":
        raise KeyError(layer_id)
    from .app import create_app
    return create_app(database_url).state.prospect_fc()
