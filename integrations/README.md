# GIS integrations: ArcGIS Pro, QGIS, GeoLibre

Every layer this package produces can reach your GIS three ways.

| Layer id | Title | Geometry |
|---|---|---|
| `prospects` | Exploration prospects | Point |

## 1. Live feature service (OGC API - Features)

```bash
prospecthub serve --port 8000          # web app; feature service at http://127.0.0.1:8000/ogc
```

* **ArcGIS Pro**: Insert > Connections > Server > **New OGC API Server**, URL `http://127.0.0.1:8000/ogc`.
  The collections appear under *Servers* in the Catalog pane; drag one onto the map.
  ArcGIS Pro treats OGC API layers as read-only.
* **QGIS**: Layer > Add Layer > **Add WFS / OGC API - Features Layer** > New, URL `http://127.0.0.1:8000/ogc`.
* **GeoLibre**: use the plugin below, or any client that reads GeoJSON from
  `/collections/<id>/items`.

The service requires a Prospect Hub login (HTTP Basic): enter your username and password in
the ArcGIS Pro / QGIS connection dialog or in the plug-ins. Viewer role is enough to read.
Serve over HTTPS (reverse proxy) so credentials are encrypted in transit.

## 2. Plug-ins

| Platform | Folder | Install |
|---|---|---|
| ArcGIS Pro | `arcgis_pro/ProspectHub.pyt` | Catalog > Toolboxes > Add Toolbox |
| QGIS 3.22+ | `qgis/prospect_hub/` | copy the folder into your QGIS profile's `python/plugins/`, then enable it in Plugins > Manage |
| GeoLibre | `geolibre/prospect-hub/` | GeoLibre plugin manager > install from folder, zip or the raw `plugin.json` URL |

The ArcGIS Pro toolbox copies service layers into a geodatabase as editable feature classes,
or builds them locally if the package is installed in a clone of Pro's Python environment.
These plug-ins are not exercised by CI (no ArcGIS licence, QGIS or GeoLibre runtime in CI);
please report issues.

## 3. Files

```bash
prospecthub export layers/                 # GeoJSON (no extra dependencies)
pip install ".[gis]"
prospecthub export layers/ --format gpkg   # GeoPackage: ArcGIS Pro, QGIS
prospecthub export layers/ --format parquet  # GeoParquet: QGIS, GeoLibre (cloud-native)
prospecthub export layers/ --format fgb    # FlatGeobuf: QGIS, GeoLibre (cloud-native)
```

All outputs use WGS 84 longitude/latitude (EPSG:4326).
