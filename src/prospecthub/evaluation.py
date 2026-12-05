"""Prospect evaluation: probabilistic volumetrics, geological chance of success, expected value.

Conventions follow common industry practice (see Otis & Schneidermann 1997; Rose 2001):

* Each uncertain input is an 80% range ``(low, high)``: the 10th and 90th percentiles.
  For volume-increasing inputs this is (P90, P10) in the exceedance convention (P90 is the
  value exceeded with 90% probability). For water saturation just give (low, high). Positive quantities (gross rock volume) are sampled
  from a lognormal fitted to P90 and P10; fractions (net-to-gross, porosity, water
  saturation, recovery factor) from a normal fitted to P90 and P10 and truncated to
  [0, 1]. A fixed value can be given by setting P90 = P10.
* In-place volume at surface conditions:
  ``HCIIP = GRV * NTG * porosity * (1 - Sw) / B`` (B = Bo for oil, Bg for gas, rm3/sm3).
* Geological chance of success ``Pg`` is the product of independent play/prospect factors
  (source, reservoir, trap, seal, timing/migration). Independence is an assumption the
  team must judge; shared play risk belongs in the play, not repeated per prospect.
* Expected monetary value ``EMV = Pg * NPV_success - (1 - Pg) * dry_hole_cost``.

Volumes are *prospective resources* in the SPE-PRMS sense: estimates for undiscovered
accumulations, to be reported with their chance of success, never added to reserves.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np

Z90 = 1.2815515655446004          # standard normal quantile for 90%
BBL_PER_M3 = 6.289814
SCF_PER_M3 = 35.314667
RISK_FACTORS = ["source", "reservoir", "trap", "seal", "timing_migration"]


def _check_range(name, p90, p10, lo=None, hi=None):
    if p90 > p10:
        raise ValueError(f"{name}: P90 ({p90}) must not exceed P10 ({p10})")
    if lo is not None and p90 < lo or hi is not None and p10 > hi:
        raise ValueError(f"{name}: values must lie in [{lo}, {hi}]")


def sample_lognormal(p90: float, p10: float, n: int, rng) -> np.ndarray:
    _check_range("lognormal", p90, p10, lo=1e-12)
    if p90 == p10:
        return np.full(n, float(p90))
    mu = (np.log(p90) + np.log(p10)) / 2
    sigma = (np.log(p10) - np.log(p90)) / (2 * Z90)
    return rng.lognormal(mu, sigma, n)


def sample_fraction(p90: float, p10: float, n: int, rng) -> np.ndarray:
    _check_range("fraction", p90, p10, lo=0.0, hi=1.0)
    if p90 == p10:
        return np.full(n, float(p90))
    mu, sd = (p90 + p10) / 2, (p10 - p90) / (2 * Z90)
    x = rng.normal(mu, sd, n)
    bad = (x < 0) | (x > 1)
    while bad.any():                                   # truncate by resampling
        x[bad] = rng.normal(mu, sd, bad.sum())
        bad = (x < 0) | (x > 1)
    return x


def percentiles(x: np.ndarray) -> Dict[str, float]:
    """Exceedance convention: P90 = 10th percentile of the distribution."""
    return {"P90": float(np.percentile(x, 10)), "P50": float(np.percentile(x, 50)),
            "P10": float(np.percentile(x, 90)), "mean": float(np.mean(x))}


@dataclass
class ProspectInputs:
    fluid: str = "oil"                       # "oil" or "gas"
    grv_mcm: tuple = (50.0, 400.0)           # gross rock volume, million m3 (P90, P10)
    ntg: tuple = (0.5, 0.8)
    porosity: tuple = (0.15, 0.25)
    sw: tuple = (0.25, 0.45)                 # (low, high); high Sw is the pessimistic case
    fvf: float = 1.3                         # Bo (oil) or Bg (gas), rm3/sm3
    recovery: tuple = (0.25, 0.40)
    risk: Dict[str, float] = field(default_factory=lambda: {k: 1.0 for k in RISK_FACTORS})
    npv_success_musd: Optional[float] = None
    dry_hole_cost_musd: Optional[float] = None

    @classmethod
    def from_dict(cls, d: dict) -> "ProspectInputs":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        for k in ("grv_mcm", "ntg", "porosity", "sw", "recovery"):
            if k in known:
                known[k] = tuple(float(v) for v in known[k])
        return cls(**known)

    def validate(self) -> List[str]:
        errs = []
        if self.fluid not in ("oil", "gas"):
            errs.append("fluid must be 'oil' or 'gas'")
        for k in ("grv_mcm", "ntg", "porosity", "sw", "recovery"):
            p90, p10 = getattr(self, k)
            try:
                if k == "grv_mcm":
                    _check_range(k, p90, p10, lo=1e-12)
                elif k == "sw":                     # Sw: P90 (low HC) is the higher Sw
                    _check_range(k, min(p90, p10), max(p90, p10), 0.0, 1.0)
                else:
                    _check_range(k, p90, p10, 0.0, 1.0)
            except ValueError as e:
                errs.append(str(e))
        if not self.fvf > 0:
            errs.append("fvf must be positive")
        for k, v in self.risk.items():
            if not 0 <= v <= 1:
                errs.append(f"risk factor {k} must be in [0, 1]")
        return errs


def evaluate(inp: ProspectInputs, n: int = 20000, seed: int = 0) -> dict:
    """Run the Monte Carlo and return volumes, chance of success and expected value."""
    errs = inp.validate()
    if errs:
        raise ValueError("; ".join(errs))
    rng = np.random.default_rng(seed)
    grv = sample_lognormal(*inp.grv_mcm, n, rng) * 1e6
    ntg = sample_fraction(*inp.ntg, n, rng)
    phi = sample_fraction(*inp.porosity, n, rng)
    sw = sample_fraction(*sorted(inp.sw), n, rng)
    rf = sample_fraction(*inp.recovery, n, rng)
    hciip_m3 = grv * ntg * phi * (1 - sw) / inp.fvf
    if inp.fluid == "oil":
        unit, conv = "MMbbl", BBL_PER_M3 / 1e6
    else:
        unit, conv = "Bcf", SCF_PER_M3 / 1e9
    inplace = hciip_m3 * conv
    recoverable = inplace * rf
    pg = float(np.prod([inp.risk.get(k, 1.0) for k in inp.risk])) if inp.risk else 1.0
    rec = percentiles(recoverable)
    out = {"unit": unit, "in_place": percentiles(inplace), "recoverable": rec, "pg": pg,
           "risked_mean_recoverable": pg * rec["mean"],
           "swanson_mean": 0.3 * rec["P90"] + 0.4 * rec["P50"] + 0.3 * rec["P10"],
           "p10_p90_ratio": rec["P10"] / rec["P90"] if rec["P90"] > 0 else None, "iterations": n}
    if inp.npv_success_musd is not None and inp.dry_hole_cost_musd is not None:
        out["emv_musd"] = pg * inp.npv_success_musd - (1 - pg) * inp.dry_hole_cost_musd
    return out


def portfolio(prospects: List[dict], n: int = 20000, seed: int = 1) -> dict:
    """Aggregate several evaluated prospects, assuming independent success.

    Each item needs ``pg`` and ``recoverable`` (P90/P50/P10 dict). Success is drawn as
    Bernoulli(pg); volume given success as a lognormal through that prospect's P90/P10.
    Returns the distribution of total discovered volume and of the number of discoveries.
    """
    rng = np.random.default_rng(seed)
    total = np.zeros(n)
    hits = np.zeros(n, int)
    for p in prospects:
        r = p["recoverable"]
        success = rng.random(n) < p["pg"]
        vol = sample_lognormal(max(r["P90"], 1e-9), max(r["P10"], r["P90"], 1e-9), n, rng)
        total += np.where(success, vol, 0.0)
        hits += success
    return {"total": percentiles(total), "p_no_discovery": float(np.mean(hits == 0)),
            "expected_discoveries": float(hits.mean()), "prospects": len(prospects)}
