"""Shared artifact helpers: deterministic writers, HTML chrome."""

from __future__ import annotations

import json
from pathlib import Path

CSS = """
body { font: 14px/1.45 -apple-system, 'Segoe UI', sans-serif; color: #1a1d21;
       max-width: 1080px; margin: 2rem auto; padding: 0 1rem; }
h1 { font-size: 1.5rem; border-bottom: 2px solid #2b6cb0; padding-bottom: .3rem; }
h2 { font-size: 1.15rem; margin-top: 1.6rem; color: #2b6cb0; }
table { border-collapse: collapse; width: 100%; margin: .6rem 0; }
th, td { border: 1px solid #cbd5e0; padding: .35rem .55rem; text-align: left;
         vertical-align: top; }
th { background: #edf2f7; }
.pass { color: #22733d; font-weight: 600; } .fail { color: #b91c1c; font-weight: 700; }
.skip { color: #92610e; font-weight: 600; }
.p0 { background: #fef3c7; } .p2 { background: #d1fae5; }
.small { color: #556; font-size: .85em; }
code { background: #f1f5f9; padding: 0 .25em; }
svg { max-width: 100%; height: auto; }
.stepbox { border: 1px solid #cbd5e0; border-radius: 6px; padding: .8rem 1rem;
           margin: .8rem 0; }
"""


def html_page(title: str, body: str, subtitle: str = "") -> str:
    sub = f"<p class='small'>{subtitle}</p>" if subtitle else ""
    return (
        "<!DOCTYPE html>\n<html><head><meta charset='utf-8'>"
        f"<title>{title}</title><style>{CSS}</style></head>\n"
        f"<body><h1>{title}</h1>{sub}\n{body}\n</body></html>\n"
    )


def table(headers: list[str], rows: list[list[str]], row_classes: list[str] | None = None) -> str:
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = []
    for i, r in enumerate(rows):
        cls = f" class='{row_classes[i]}'" if row_classes and row_classes[i] else ""
        body.append(f"<tr{cls}>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>")
    return f"<table><tr>{head}</tr>{''.join(body)}</table>"


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def write_json(path: Path, obj) -> None:
    write_text(path, json.dumps(obj, indent=2, sort_keys=True) + "\n")


def write_csv(path: Path, headers: list[str], rows: list[list]) -> None:
    def esc(v) -> str:
        s = str(v)
        return f'"{s.replace(chr(34), chr(34) * 2)}"' if ("," in s or '"' in s) else s

    lines = [",".join(headers)] + [",".join(esc(c) for c in r) for r in rows]
    write_text(path, "\n".join(lines) + "\n")


def fmt_q(pq, unit: str | None = None, digits: int = 2) -> str:
    q = pq.q if hasattr(pq, "q") else pq
    if unit:
        q = q.to(unit)
    return f"{q.magnitude:.{digits}f} {q.units:~}"
