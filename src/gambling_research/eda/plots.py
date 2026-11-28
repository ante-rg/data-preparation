"""Static research figures. Decimal-to-float conversion occurs only for plotting."""
from pathlib import Path
from datetime import date, timezone
import os
import tempfile

# Keep matplotlib cache writes outside the user's home and avoid GUI backends.
os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "ante-matplotlib"))
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from .coverage import PlayerView

COLORS = {"REAL": "#2563a6", "BONUS": "#d97706", "MIXED": "#7c3aed"}


def date_axis(ax) -> None:
    """Keep the year visible for histories spanning multiple calendar years."""
    locator = mdates.AutoDateLocator(minticks=3, maxticks=8)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator, tz=timezone.utc))


def overview(views: list[PlayerView], sensitivity: list[dict], path: Path) -> None:
    if not views:
        fig, ax = plt.subplots(figsize=(9, 3))
        ax.text(.5, .5, "No histories eligible for EDA; see exclusions", ha="center")
        ax.axis("off")
    else:
        fig, axes = plt.subplots(1, 2, figsize=(13, max(4, len(views)*.45)), layout="constrained")
        for i, view in enumerate(views):
            if len(view.events):
                first, last = view.events.timestamp.iloc[0], view.events.timestamp.iloc[-1]
                axes[0].plot([first,last], [i,i], "o-", color="#2563a6", markersize=4)
            for gap in sorted({r["gap_minutes"] for r in sensitivity}):
                value = next(r["sessions"] for r in sensitivity if r["file"] == view.file and r["gap_minutes"] == gap)
                axes[1].scatter(value, i, label=f"{gap:g} min" if i == 0 else None,
                                color=plt.get_cmap("tab10")(sorted({r["gap_minutes"] for r in sensitivity}).index(gap)%10),
                                marker={0:"o",1:"s",2:"^"}.get(sorted({r["gap_minutes"] for r in sensitivity}).index(gap)%3,"o"))
        for ax in axes:
            ax.set_yticks(range(len(views)), [v.player_id for v in views])
            ax.grid(alpha=.2)
        axes[0].set_title("First-to-last recorded event span\nCompleteness unverified")
        date_axis(axes[0])
        axes[0].set_xlabel("UTC date")
        axes[1].set_title("Session count sensitivity")
        axes[1].set_xlabel("Sessions of eligible rounds")
        axes[1].legend()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def player_timeline(view: PlayerView, daily: list[dict], path: Path) -> None:
    fig, axes = plt.subplots(3, 1, figsize=(12, 8), sharex=True, layout="constrained")
    dates = [date.fromisoformat(r["date_utc"]) for r in daily]
    axes[0].bar(dates, [r["rounds"] for r in daily], color="#2563a6")
    axes[0].set_ylabel("Eligible rounds")
    for funding, group in view.rounds.groupby("funding_source", sort=True):
        axes[1].scatter(list(group.timestamp), [float(x) for x in group.bet_amount],
                        s=5, alpha=.5, color=COLORS.get(funding), label=funding, rasterized=True)
    axes[1].set_ylabel(f"Stake ({view.currency})")
    if len(view.rounds):
        axes[1].legend(loc="upper right")
    flows = view.events.loc[view.events.event_type.eq("DepositWithdraw")]
    for positive, label, color in [(True, "Deposits", "#16845b"), (False, "Withdrawals", "#bc4141")]:
        group = flows.loc[flows.amount.map(lambda a: a>0 if positive else a<0)]
        if len(group):
            axes[2].vlines(list(group.timestamp), 0, [float(a) for a in group.amount], color=color, label=label)
            axes[2].scatter(list(group.timestamp), [float(a) for a in group.amount], s=12, color=color)
    for ax in axes:
        for t in view.events.loc[view.events.event_type.eq("selfexclusevOn"), "timestamp"]:
            ax.axvline(t, color="#555555", linestyle=":", alpha=.6)
        date_axis(ax)
        ax.grid(alpha=.2)
    if len(flows.loc[flows.amount.map(lambda a: a != 0)]):
        axes[2].legend()
    if flows.empty:
        axes[2].text(.5, .5, "No recorded DepositWithdraw events in scope", ha="center", transform=axes[2].transAxes, color="#555555")
    axes[2].axhline(0, color="#777777", linewidth=.6)
    axes[2].set_ylabel(f"Signed flow ({view.currency})")
    axes[2].set_xlabel("UTC date; dotted lines mark self-exclusion events")
    fig.suptitle(f"Player {view.player_id} • {view.currency} • descriptive history\nDaily recorded activity; blank dates have unverified coverage", fontsize=12)
    fig.savefig(path, dpi=140)
    plt.close(fig)


def cohort_overview(coverage: list[dict], sensitivity: list[dict], path: Path) -> None:
    """Readable overview for large datasets: count summaries, never pooled money."""
    import numpy as np
    from collections import Counter
    fig, axes = plt.subplots(1, 3, figsize=(14, 4), layout="constrained")
    groups = Counter(str(Path(r["file"]).parent) for r in coverage)
    if coverage:
        axes[0].bar(list(groups), list(groups.values()), color="#2563a6")
        axes[1].hist([r["round_active_days"] for r in coverage], bins=30, color="#2563a6")
        gaps = sorted({r["gap_minutes"] for r in sensitivity})
        for gap in gaps:
            records = [r for r in sensitivity if r["gap_minutes"] == gap]
            axes[2].bar(str(gap), sum(r["sessions"] for r in records), color="#2563a6")
        axes[0].tick_params(axis="x", rotation=45)
    else:
        axes[0].text(.5,.5,"No eligible histories",ha="center")
    axes[0].set_title("Eligible histories by source folder")
    axes[0].set_ylabel("Histories")
    axes[1].set_title("Recorded round-active days")
    axes[1].set_xlabel("UTC days; completeness unverified")
    axes[1].set_ylabel("Histories")
    axes[2].set_title("Session count sensitivity")
    axes[2].set_xlabel("Inactivity threshold (minutes)")
    axes[2].set_ylabel("Total sessions")
    for ax in axes:
        ax.grid(axis="y",alpha=.2)
    fig.savefig(path,dpi=150)
    plt.close(fig)
