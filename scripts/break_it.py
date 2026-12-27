"""Break the triage system on purpose, so you can practise finding the cause from the trace.

    python scripts/break_it.py list
    python scripts/break_it.py apply <name>      # one bad change, with a backup
    python scripts/break_it.py restore           # undo everything

Work in pairs: your partner runs `apply` without telling you which one. You notice it in the scores or the alert,
open the newest failed trace, name the layer, and roll back. Then write five lines in OPS.md and add a test case.
After `apply`, run the test set (python scripts/langsmith_eval.py --local) or restart the service to see the effect.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKUP = ".break_backup"

BREAKS = {
    "pii": ("services/triage/app/guardrails.py",
            '("credit_card", re.compile(r"\\b[3-6]\\d{3}(?:[ .-]?\\d{4}){2}[ .-]?\\d{1,7}\\b|\\b3[47]\\d{2}[ .-]?\\d{6}[ .-]?\\d{5}\\b")),',
            '("credit_card", re.compile(r"\\bNEVER_MATCHES_A_CARD\\b")),',
            "Card numbers stop being redacted"),
    "category": ("services/triage/app/providers.py",
                 'r"breach", r"leak(?:ed)?", r"unauthori[sz]ed (?:access|login)", r"vulnerab", r"compromis", r"exposed (?:data|credentials|keys?)", r"suspicious login"]',
                 'r"zzbreach"]',
                 "Security words stop being recognised"),
    "account": ("services/triage/app/pipeline.py",
                "if m and m.group(1) in self.by_domain:",
                "if m and m.group(1) in ():",
                "No sender is matched to a customer account"),
    "override": ("config/policy.yaml",
                 "  mode: force_p1            # force_p1 | floor | off",
                 "  mode: off                 # force_p1 | floor | off",
                 "VIP and top-billing customers lose their priority boost"),
}


def apply(name: str, root: Path = ROOT) -> str:
    rel, old, new, what = BREAKS[name]
    f = root / rel
    text = f.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"{name}: the line to change was not found exactly once in {rel} (already broken?)")
    bak = root / BACKUP / rel
    if not bak.exists():
        bak.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, bak)
    f.write_text(text.replace(old, new), encoding="utf-8", newline="")
    return rel


def restore(root: Path = ROOT) -> list[str]:
    done = []
    base = root / BACKUP
    for bak in sorted(base.rglob("*")) if base.exists() else []:
        if bak.is_file():
            rel = bak.relative_to(base)
            shutil.copy2(bak, root / rel)
            done.append(str(rel).replace("\\", "/"))
    shutil.rmtree(base, ignore_errors=True)
    return done


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["list", "apply", "restore"])
    ap.add_argument("name", nargs="?", choices=sorted(BREAKS))
    a = ap.parse_args()
    if a.cmd == "list":
        for k, (rel, _o, _n, what) in BREAKS.items():
            print(f"{k:<10} {what}")
        return 0
    if a.cmd == "restore":
        files = restore()
        print("Restored:", ", ".join(files) if files else "nothing to restore")
        return 0
    if not a.name:
        ap.error("apply needs a name (see: list)")
    print(f"Applied a bad change to {apply(a.name)}. Now find it. (python scripts/break_it.py restore undoes it)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
