def classFactory(iface):  # QGIS entry point
    from .plugin import Plugin
    return Plugin(iface)
