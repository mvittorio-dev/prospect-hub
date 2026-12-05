"""Self-hosted prospect register with probabilistic evaluation and GIS feature service."""
from .evaluation import ProspectInputs, evaluate, portfolio

__all__ = ["ProspectInputs", "evaluate", "portfolio", "create_app"]
__version__ = "0.1.0"


def create_app(database_url=None):
    from .app import create_app as _create
    return _create(database_url)
