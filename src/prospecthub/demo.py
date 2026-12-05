"""Five fictitious prospects for trying the app. Names, locations and numbers are invented."""
from __future__ import annotations

from sqlalchemy import select

from .db import AuditLog, Prospect, ProspectVersion
from .evaluation import ProspectInputs, evaluate

DEMO = [
    ("Aurora", "Northern Basin", "Block 7", "Upper Jurassic turbidite", "drill-ready", 3.10, 61.20, "oil",
     dict(grv_mcm=[120, 900], ntg=[0.55, 0.8], porosity=[0.18, 0.26], sw=[0.2, 0.4], fvf=1.35,
          recovery=[0.3, 0.45], risk=dict(source=0.9, reservoir=0.7, trap=0.6, seal=0.8, timing_migration=0.85),
          npv_success_musd=850, dry_hole_cost_musd=70)),
    ("Borealis", "Northern Basin", "Block 7", "Upper Jurassic turbidite", "prospect", 3.25, 61.05, "oil",
     dict(grv_mcm=[60, 420], ntg=[0.5, 0.75], porosity=[0.16, 0.24], sw=[0.25, 0.45], fvf=1.3,
          recovery=[0.25, 0.4], risk=dict(source=0.9, reservoir=0.6, trap=0.5, seal=0.7, timing_migration=0.8),
          npv_success_musd=380, dry_hole_cost_musd=65)),
    ("Cassini", "Southern Graben", "Licence 12", "Triassic fluvial", "lead", 2.40, 60.40, "gas",
     dict(grv_mcm=[200, 1500], ntg=[0.35, 0.6], porosity=[0.12, 0.2], sw=[0.25, 0.45], fvf=0.005,
          recovery=[0.6, 0.8], risk=dict(source=0.8, reservoir=0.5, trap=0.6, seal=0.6, timing_migration=0.7))),
    ("Dione", "Southern Graben", "Licence 12", "Triassic fluvial", "prospect", 2.55, 60.30, "gas",
     dict(grv_mcm=[150, 800], ntg=[0.4, 0.65], porosity=[0.13, 0.21], sw=[0.2, 0.4], fvf=0.0045,
          recovery=[0.6, 0.8], risk=dict(source=0.8, reservoir=0.6, trap=0.7, seal=0.65, timing_migration=0.75),
          npv_success_musd=420, dry_hole_cost_musd=55)),
    ("Europa", "Northern Basin", "Block 9", "Palaeocene sandstone", "lead", 2.90, 61.60, "oil",
     dict(grv_mcm=[40, 300], ntg=[0.6, 0.85], porosity=[0.22, 0.3], sw=[0.2, 0.35], fvf=1.25,
          recovery=[0.35, 0.5], risk=dict(source=0.95, reservoir=0.8, trap=0.4, seal=0.6, timing_migration=0.9))),
]


def load_demo(Session, owner: str = "demo") -> int:
    n = 0
    with Session() as s:
        for name, basin, block, play, status, lon, lat, fluid, inputs in DEMO:
            if s.scalar(select(Prospect).where(Prospect.name == name)):
                continue
            inputs = {"fluid": fluid, **inputs}
            p = Prospect(name=name, basin=basin, block=block, play=play, status=status, lon=lon, lat=lat,
                         owner=owner)
            p.versions.append(ProspectVersion(version=1, author=owner, note="demo data (fictitious)",
                                              inputs=inputs, results=evaluate(ProspectInputs.from_dict(inputs))))
            s.add(p)
            s.flush()
            s.add(AuditLog(username=owner, action="create", prospect_id=p.id, detail="demo data"))
            n += 1
        s.commit()
    return n
