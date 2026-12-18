"""OpenTax 会計の帳簿一式（残高試算表・固定資産台帳・決算書・総勘定元帳・仕訳帳）を HTML 1枚にする。"""
from __future__ import annotations

import html

from . import (CLASSES, accounts_for_kessan, asset_check, chart, class_check, depreciation, entries, ledger,
               trial_balance, with_depreciation, _date)

CSS = """
body{font-family:"Yu Gothic","Hiragino Sans",sans-serif;margin:16px;color:#222;background:#fff}
h1{font-size:20px}h2{font-size:17px;border-left:6px solid #9acd32;padding-left:8px;margin-top:28px}
table{border-collapse:collapse;margin:8px 0;font-size:13px}th,td{border:1px solid #bbb;padding:3px 6px}
th{background:#f3f8e8}td.n{text-align:right;font-variant-numeric:tabular-nums}tr.sum td{font-weight:bold;background:#fafafa}
.note{color:#a33}.wrap{overflow-x:auto}
"""


def _e(s) -> str:
    return html.escape("" if s is None else str(s))


def _y(v) -> str:
    if v is None or v == "":
        return ""
    return f"△{-v:,}" if v < 0 else f"{v:,}"


def _table(head, rows, nums=frozenset(), sums=frozenset()) -> str:
    h = "".join(f"<th>{_e(x)}</th>" for x in head)
    body = []
    for i, r in enumerate(rows):
        tds = "".join(f'<td class="n">{_y(v)}</td>' if j in nums else f"<td>{_e(v)}</td>" for j, v in enumerate(r))
        body.append(f'<tr{" class=sum" if i in sums else ""}>{tds}</tr>')
    return f'<div class="wrap"><table><tr>{h}</tr>{"".join(body)}</table></div>'


def build(book: dict, *, make_depreciation: bool = True) -> str:
    from .. import kessan
    if make_depreciation:
        book = with_depreciation(book)
    company = (book.get("company") or {}).get("name", "")
    start, end = _date(book["period"]["start"]), _date(book["period"]["end"])
    tb = trial_balance(book)
    parts = [f"<h1>{_e(company)}　帳簿一式（{start}〜{end}）</h1>"]
    checks = asset_check(book) + class_check(book)
    if not tb["balanced"]:
        checks.insert(0, "残高試算表の借方と貸方が合いません")
    if checks:
        parts.append("<ul>" + "".join(f'<li class="note">{_e(c)}</li>' for c in checks) + "</ul>")

    rows, sums = [], set()
    for cls in CLASSES:
        rs = [r for r in tb["rows"] if r["class"] == cls]
        if not rs:
            continue
        rows += [[r["code"], r["name"], r["opening"], r["debit"], r["credit_amount"], r["closing"]] for r in rs]
        sums.add(len(rows))
        rows.append(["", f"{cls} 計", sum(r["opening"] for r in rs), sum(r["debit"] for r in rs),
                     sum(r["credit_amount"] for r in rs), sum(r["closing"] for r in rs)])
    sums.add(len(rows))
    rows.append(["", "合計", "", tb["debit_total"], tb["credit_total"], ""])
    parts.append("<h2>残高試算表</h2>" + _table(["コード", "勘定科目", "期首残高", "借方", "貸方", "期末残高"], rows, {2, 3, 4, 5}, sums))

    d = depreciation(book)
    if d["rows"]:
        rows = [[r["name"], r["kind"], r["method"], r["useful_life"], r["acquired"], r["cost"], r["book_begin"], r["limit"],
                 r["amount"], r["book_end"], r["basis"]] for r in d["rows"]]
        parts.append("<h2>固定資産台帳（減価償却）</h2>" + _table(
            ["資産", "種類", "償却方法", "耐用年数", "取得日", "取得価額", "期首帳簿価額", "償却限度額" if not d["individual"] else "償却費（計算）",
             "当期償却額", "期末帳簿価額", "計算"], rows, {5, 6, 7, 8, 9}))
        if d["notes"]:
            parts.append("<ul>" + "".join(f'<li class="note">{_e(n)}</li>' for n in d["notes"]) + "</ul>")

    if (book.get("company") or {}).get("kind") != "個人":
        k = kessan.build(accounts_for_kessan(book), company, start, end)
        parts.append(f"<h2>決算書</h2><style>{kessan.CSS}</style>" + kessan.html_of(k))

    ch = chart(book)
    led = []
    for r in tb["rows"]:
        rs = ledger(book, r["name"])
        led.append(f"<h3>{_e(r['code'])} {_e(r['name'])}</h3>" + _table(
            ["日付", "番号", "相手科目", "摘要", "借方", "貸方", "残高"],
            [[x["date"], x["no"], x["counter"], x["memo"], x["debit"] or "", x["credit"] or "", x["balance"]] for x in rs], {4, 5, 6}))
    parts.append("<h2>総勘定元帳</h2>" + "".join(led))

    rows = []
    for e in entries(book):
        for i, ln in enumerate(e["lines"]):
            rows.append([e["date"] if i == 0 else "", e["no"] if i == 0 else "", ch[ln["account"]]["code"], ln["account"],
                         ln["amount"] if ln["side"] == "dr" else "", ln["amount"] if ln["side"] == "cr" else "",
                         (ln["memo"] or e["memo"]) if i == 0 or ln["memo"] else ""])
    parts.append("<h2>仕訳帳</h2>" + _table(["日付", "番号", "コード", "勘定科目", "借方", "貸方", "摘要"], rows, {4, 5}))
    return (f'<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>帳簿一式</title><style>{CSS}</style></head><body>{''.join(parts)}</body></html>")
