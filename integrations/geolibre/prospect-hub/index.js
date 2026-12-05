// GeoLibre plugin for Prospect Hub.
// Load it from GeoLibre's plugin manager by pointing at this folder (plugin.json + index.js),
// a .zip of it, or the raw HTTPS URL of plugin.json. Not exercised by CI.
const LAYERS = [{"id": "prospects", "title": "Exploration prospects"}];
const DEFAULT_URL = "http://127.0.0.1:8000/ogc";

async function fetchAll(root, id, auth) {
  const features = [];
  const headers = auth ? { Authorization: "Basic " + btoa(auth) } : {};
  let next = `${root.replace(/\/$/, "")}/collections/${id}/items?limit=1000`;
  while (next) {
    const page = await (await fetch(next, { headers })).json();
    features.push(...(page.features || []));
    const link = (page.links || []).find((l) => l.rel === "next");
    next = link ? link.href : null;
  }
  return { type: "FeatureCollection", features };
}

let unregister = null;

const plugin = {
  id: "prospect-hub",
  name: "Prospect Hub",
  version: "0.1.0",
  activate(app) {
    unregister = app.registerToolbarMenu?.({
      id: "prospect-hub-menu",
      label: "Prospect Hub",
      items: [
        {
          id: "prospect-hub-service",
          label: "Load from OGC API service...",
          onSelect: async () => {
            const root = window.prompt("prospecthub OGC API - Features URL", DEFAULT_URL);
            if (!root) return;
            const user = window.prompt("Username (leave empty if the service is open)", "");
            const auth = user ? `${user}:${window.prompt("Password", "") || ""}` : null;
            for (const layer of LAYERS) {
              const data = await fetchAll(root, layer.id, auth);
              app.addGeoJsonLayer?.(layer.title, data, `${root}/collections/${layer.id}`);
            }
          },
        },
        {
          id: "prospect-hub-geojson",
          label: "Load GeoJSON from URL...",
          onSelect: async () => {
            const url = window.prompt("GeoJSON URL (WGS 84)");
            if (!url) return;
            const data = await (await fetch(url)).json();
            app.addGeoJsonLayer?.(url.split("/").pop(), data, url);
          },
        },
      ],
    });
  },
  deactivate() {
    if (typeof unregister === "function") unregister();
    unregister = null;
  },
};

export default plugin;
export { plugin };
