"""Render docs/PROGRESS.md from docs/progress.csv (the single source of truth for build progress)."""

import csv
import sys
from collections import OrderedDict
from pathlib import Path

ICON = {"Done": "✅", "In progress": "🔄", "Blocked": "⛔", "Not started": "⬜"}


def main(root: Path) -> None:
    rows = list(csv.DictReader((root / "docs/progress.csv").open(encoding="utf-8")))
    done = sum(r["status"] == "Done" for r in rows)
    mvp = [r for r in rows if int(r["phase"]) <= 7]
    mvp_done = sum(r["status"] == "Done" for r in mvp)
    out = [
        "# Build progress",
        "",
        "Generated from `docs/progress.csv` by `scripts/render_progress.py`. Live view: the PSX Bot build progress dashboard.",
        "",
        f"**MVP (Phases 1–7):** {mvp_done}/{len(mvp)} tasks done ({round(100 * mvp_done / len(mvp))}%). "
        f"**All tasks:** {done}/{len(rows)}.",
        "",
        "Legend: ✅ done · 🔄 in progress · ⛔ blocked · ⬜ not started",
        "",
    ]
    phases: OrderedDict[str, list] = OrderedDict()
    for r in rows:
        phases.setdefault(f"Phase {r['phase']} — {r['phase_name']}", []).append(r)
    for name, items in phases.items():
        d = sum(i["status"] == "Done" for i in items)
        out += [f"## {name} ({d}/{len(items)})", "", "| | Task | Module | Title | Note |", "|---|---|---|---|---|"]
        for i in items:
            out.append(f"| {ICON[i['status']]} | {i['task_id']} | `{i['module']}` | {i['title']} | {i['note']} |")
        out.append("")
    mods: OrderedDict[str, list] = OrderedDict()
    for r in rows:
        mods.setdefault(r["module"], []).append(r)
    out += ["## By module", "", "| Module | Done | Total |", "|---|---:|---:|"]
    for m, items in sorted(mods.items()):
        out.append(f"| `{m}` | {sum(i['status'] == 'Done' for i in items)} | {len(items)} |")
    (root / "docs/PROGRESS.md").write_text("\n".join(out) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1])
