"""Builds gui/index.html from gui/template.html + gui/data.json (the console prototype)."""
from pathlib import Path
root = Path(__file__).resolve().parents[1] / "gui"
data = (root / "data.json").read_text(encoding="utf-8").replace("</", "<\\/")
(root / "index.html").write_text((root / "template.html").read_text(encoding="utf-8").replace("/*DATA*/", data))
print("wrote gui/index.html")
