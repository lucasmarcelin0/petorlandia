"""Monta o HTML da prática para download, sem servidor ou compilador JS."""
from base64 import b64encode
from pathlib import Path
import json
import re
import sys

ARCADE = Path(__file__).resolve().parents[1] / "static" / "easter_egg"


def portable():
    page = (ARCADE / "musica.html").read_text(encoding="utf-8")
    scores = {}
    for file in sorted((ARCADE / "partituras").glob("*.musicxml")):
        raw = file.read_bytes()
        title = re.search(r"<work-title>(.*?)</work-title>", raw.decode("utf-8"))
        scores[file.name] = {
            "label": title[1] if title else file.stem,
            "data": b64encode(raw).decode("ascii"),
        }
    payload = json.dumps(scores).replace("<", r"\u003c")
    css = (ARCADE / "ritmo.css").read_text(encoding="utf-8")
    page = re.sub(r'<link rel="stylesheet" [^>]+>', lambda m: f"<style>{css}</style>", page)
    scripts = re.findall(r'<script defer src="([\w.-]+)\?[^"]*"></script>', page)
    page = re.sub(r'<script defer src="[^"]+"></script>', "", page)
    source = [f"window.localScores={payload};"]
    for filename in scripts:
        code = (ARCADE / filename).read_text(encoding="utf-8")
        code = code.replace('href="/surpresa"', 'href="https://www.petorlandia.com.br/surpresa"')
        source.append(code.replace("</script", r"<\/script"))
    return page.replace("</body>", "<script>\n" + "\n".join(source) + "\n</script></body>")


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(portable(), encoding="utf-8")
