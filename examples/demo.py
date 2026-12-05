"""Evaluate the fictitious demo portfolio and draw a risk-reward chart (no server needed).

    python examples/demo.py [--quick]
"""
import pathlib

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from prospecthub.demo import DEMO
from prospecthub.evaluation import ProspectInputs, evaluate, portfolio

out = pathlib.Path("outputs")
out.mkdir(exist_ok=True)

rows = []
for name, basin, block, play, status, lon, lat, fluid, inputs in DEMO:
    r = evaluate(ProspectInputs.from_dict({"fluid": fluid, **inputs}))
    rows.append((name, status, r))
    rec = r["recoverable"]
    emv = f"{r['emv_musd']:.0f}" if "emv_musd" in r else "-"
    print(f"{name:9s} {status:12s} Pg {r['pg']:.2f}  P90/P50/P10 {rec['P90']:6.0f} / {rec['P50']:6.0f} / "
          f"{rec['P10']:6.0f} {r['unit']:5s}  risked mean {r['risked_mean_recoverable']:6.0f}  EMV {emv} MUSD")

for unit in ("MMbbl", "Bcf"):
    group = [r for _, _, r in rows if r["unit"] == unit]
    p = portfolio(group)
    print(f"\n{unit} portfolio ({p['prospects']} prospects): expected discoveries {p['expected_discoveries']:.2f}, "
          f"chance of no discovery {p['p_no_discovery']:.0%}, total P90/P50/P10 "
          f"{p['total']['P90']:.0f} / {p['total']['P50']:.0f} / {p['total']['P10']:.0f}")

fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
for ax, unit in zip(axes, ("MMbbl", "Bcf")):
    for name, status, r in rows:
        if r["unit"] != unit:
            continue
        rec = r["recoverable"]
        ax.errorbar(r["pg"], rec["P50"], yerr=[[rec["P50"] - rec["P90"]], [rec["P10"] - rec["P50"]]],
                    fmt="o", capsize=4, ms=8)
        ax.annotate(f"{name}\n({status})", (r["pg"], rec["P50"]), textcoords="offset points",
                    xytext=(8, 4), fontsize=8)
    ax.set_xlabel("Geological chance of success (Pg)")
    ax.set_ylabel(f"Recoverable if successful ({unit}), P90-P50-P10")
    ax.set_xlim(0, 0.5)
    ax.grid(alpha=0.3)
    ax.set_title(f"Risk vs reward: {unit} prospects (fictitious)")
fig.tight_layout()
fig.savefig(out / "risk_reward.png", dpi=130)
print(f"\nWrote {out}/risk_reward.png")
