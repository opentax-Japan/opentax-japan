"""OpenTax PURPLE（会計）: 仕訳入力・総勘定元帳・残高試算表・固定資産台帳（減価償却の仕訳を自動で作る）から、決算書・別表まで一続きにする（DESIGN §37）。

帳簿は1つの JSON（opentax-kaikei/1）。計算はすべて決定的（AI を使わない）。
- 仕訳は複合仕訳（借方・貸方が何行でも）。1仕訳ごとに借方合計＝貸方合計でなければ止める。
- 科目は既定の科目一覧（rules/accounts.json）に、帳簿の accounts で足す・上書きする。区分は決算書・概況書と同じ（red.gaikyo._classify）。
- 固定資産は opentax.depreciation（耐用年数省令の償却率・法人税法施行令第48条の2ほか）で当期の償却限度額（個人は償却費）を出し、
  その額で「減価償却費／資産の科目」（直接法）の仕訳を期末の日付で作る。同じ資産の自動の仕訳は作り直すたびに置き換える。
- 残高試算表は、会計ソフトの残高試算表と同じ向き（貸方が残る科目は正）で CSV にし、そのまま申告書一式（opentax report --balance）に使える。
- 固定資産台帳は、法人税の入力の depreciation（別表十六(一)(二)）の形でも出す。
"""
from __future__ import annotations

import collections
import csv
import datetime
import io
import json
import re
from pathlib import Path

FORMAT = "opentax-kaikei/1"
RULES = Path(__file__).resolve().parent / "rules"
CLASSES = ("資産", "負債", "純資産", "売上", "売上原価", "販管費", "営業外収益", "営業外費用", "特別利益", "特別損失", "法人税等")
CREDIT_CLASSES = {"負債", "純資産", "売上", "営業外収益", "特別利益"}
PL_CLASSES = set(CLASSES[3:])
AUTO_DEP = "depreciation"
NON_DEPRECIABLE = ("土地", "借地権", "建設仮勘定", "書画骨とう", "電話加入権")


class KaikeiError(ValueError):
    """帳簿の入力の誤り（貸借の不一致・知らない科目・期間外の日付など）。"""


def _date(v) -> datetime.date:
    if isinstance(v, datetime.date):
        return v
    s = str(v).strip().replace("/", "-").replace(".", "-")
    try:
        if len(s) == 8 and s.isdigit():
            return datetime.date(int(s[:4]), int(s[4:6]), int(s[6:]))
        y, m, d = s.split("-")[:3]
        return datetime.date(int(y), int(m), int(d))
    except (ValueError, TypeError):
        raise KaikeiError(f"日付が読めません（{v}）") from None


_DIGITS = re.compile(r"-?[0-9]+")


def _int(v, where: str) -> int:
    if isinstance(v, bool):
        raise KaikeiError(f"{where}: 金額は整数（円）で入れてください")
    if isinstance(v, int):
        return v
    s = str(v).strip().replace(",", "").replace("円", "")
    if not _DIGITS.fullmatch(s):
        raise KaikeiError(f"{where}: 金額は整数（円）で入れてください（{v}）")
    return int(s)


def default_accounts() -> list[dict]:
    return json.loads((RULES / "accounts.json").read_text(encoding="utf-8"))["accounts"]


def chart(book: dict) -> dict[str, dict]:
    """科目名 → {code, name, class, credit（貸方が正の向き）}。既定の一覧に帳簿の accounts を重ねる。"""
    from ..red.uchiwake import _TOTAL_ROW
    out: dict[str, dict] = {}
    minus = _minus_cogs()
    for a in default_accounts() + list(book.get("accounts") or []):
        if not isinstance(a, dict):
            raise KaikeiError(f"accounts の中身は科目（name・code・class）にしてください（{a}）")
        name = _name(a.get("name"))
        if not name:
            raise KaikeiError("科目の name がありません")
        if a.get("class") not in CLASSES:
            raise KaikeiError(f"科目「{name}」の区分は {'・'.join(CLASSES)} のどれかにしてください")
        code = str(a.get("code") or "").strip()
        if not code:          # 残高試算表を読む側（red.uchiwake）はコードのない行を合計の行とみて飛ばす
            raise KaikeiError(f"科目「{name}」に科目コード（code）を入れてください")
        if _TOTAL_ROW.search(name):
            raise KaikeiError(f"科目「{name}」は合計の行と見分けがつかない名前です（合計・小計・計で終わる名前は使えません）")
        # 貸方が正の向きの科目は、決算書・仕訳帳の読み取り（kessan・journal）と同じ決まりで区分と科目名から決める
        credit = a["class"] in CREDIT_CLASSES or (a["class"] == "売上原価" and name in minus)
        if "credit" in a and bool(a["credit"]) != credit:
            raise KaikeiError(f"科目「{name}」の credit は区分から決まります（{a['class']}は{'貸方' if credit else '借方'}）。"
                              "評価勘定（貸倒引当金・減価償却累計額など）は使えません（減価償却は直接法）")
        out[name] = {"code": code, "name": name, "class": a["class"], "credit": credit}
    return out


def _name(v) -> str:
    return str(v or "").replace(" ", "").replace("　", "")


def _minus_cogs() -> set:
    from ..red import gaikyo as g
    return set(g.load_mapping()["items"]["IAI01435"]["accounts"])


def new_book(company: str, start, end, kind: str = "法人") -> dict:
    if kind not in ("法人", "個人"):
        raise KaikeiError("kind は 法人 か 個人 にしてください")
    return {"format": FORMAT, "company": {"name": company, "kind": kind},
            "period": {"start": str(_date(start)), "end": str(_date(end))},
            "accounts": [], "opening": {}, "entries": [], "assets": []}


def _lines(e: dict, where: str) -> list[dict]:
    """仕訳の行。簡単な形 {dr, cr, amount} は1行ずつの借方・貸方にする。"""
    if e.get("lines"):
        rows = []
        for i, ln in enumerate(e["lines"], 1):
            side = ln.get("side")
            if side not in ("dr", "cr", "借方", "貸方"):
                raise KaikeiError(f"{where} {i}行目: side は dr（借方）か cr（貸方）にしてください")
            rows.append({"side": "dr" if side in ("dr", "借方") else "cr", "account": _name(ln.get("account")),
                         "amount": _int(ln.get("amount"), f"{where} {i}行目"), "memo": ln.get("memo", "")})
        return rows
    amt = _int(e.get("amount"), where)
    return [{"side": "dr", "account": _name(e.get("dr")), "amount": amt, "memo": ""},
            {"side": "cr", "account": _name(e.get("cr")), "amount": amt, "memo": ""}]


def entries(book: dict) -> list[dict]:
    """日付順の仕訳（番号つき）。各仕訳 {no, date, memo, auto, lines}。誤りがあれば KaikeiError。"""
    ch = chart(book)
    start, end = period(book)
    out = []
    for i, e in enumerate(book.get("entries") or [], 1):
        where = f"仕訳{e.get('no', i)}"
        try:
            d = _date(e["date"])
        except (KeyError, ValueError, TypeError):
            raise KaikeiError(f"{where}: 日付が読めません（{e.get('date')}）") from None
        if not start <= d <= end:
            raise KaikeiError(f"{where}: 日付 {d} が会計期間（{start}〜{end}）の外です")
        lines = _lines(e, where)
        for ln in lines:
            if ln["account"] not in ch:
                raise KaikeiError(f"{where}: 科目「{ln['account']}」がありません（accounts に区分つきで足してください）")
            if ln["amount"] < 0:
                raise KaikeiError(f"{where}: 金額はマイナスにしないでください（借方・貸方を入れ替えます）")
        dr = sum(ln["amount"] for ln in lines if ln["side"] == "dr")
        cr = sum(ln["amount"] for ln in lines if ln["side"] == "cr")
        if dr != cr:
            raise KaikeiError(f"{where}（{d}）: 借方 {dr:,}円 と貸方 {cr:,}円 が合いません")
        if not dr:
            raise KaikeiError(f"{where}（{d}）: 金額がありません")
        out.append({"no": e.get("no", i), "date": d, "memo": e.get("memo", ""), "auto": e.get("auto"), "lines": lines,
                     "order": i})
    out.sort(key=lambda x: (x["date"], x["order"]))
    return out


def period(book: dict) -> tuple:
    """会計期間。法人は1年以内（法人税法第13条）、個人は暦年（開業の年は開業の日から12月31日まで）。"""
    p = book.get("period") or {}
    if not (p.get("start") and p.get("end")):
        raise KaikeiError("period（start・end）を入れてください")
    start, end = _date(p["start"]), _date(p["end"])
    if start > end:
        raise KaikeiError("会計期間の開始が終了より後です")
    kind = (book.get("company") or {}).get("kind", "法人")
    if kind not in ("法人", "個人"):
        raise KaikeiError("company.kind は 法人 か 個人 にしてください")
    if kind == "個人" and end != datetime.date(start.year, 12, 31):
        raise KaikeiError("個人の会計期間は暦年（開業の年は開業の日から）12月31日までにしてください")
    if kind == "法人" and end >= _years_later(start, 1):
        raise KaikeiError("法人の事業年度は1年を超えられません（法人税法第13条）")
    return start, end


def _years_later(d: datetime.date, n: int) -> datetime.date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:
        return d.replace(year=d.year + n, month=3, day=1)


def _opening(book: dict, ch: dict) -> dict[str, int]:
    """期首残高（科目の正の向き）。借方の向きの合計と貸方の向きの合計が合わなければ止める。"""
    op = {}
    for name, v in (book.get("opening") or {}).items():
        name = _name(name)
        if name not in ch:
            raise KaikeiError(f"期首残高: 科目「{name}」がありません")
        if name in op:
            raise KaikeiError(f"期首残高: 科目「{name}」が2回あります")
        if ch[name]["class"] in PL_CLASSES:
            raise KaikeiError(f"期首残高: 損益の科目「{name}」に期首残高は入れません")
        op[name] = _int(v, f"期首残高 {name}")
    dr = sum(v for n, v in op.items() if not ch[n]["credit"])
    cr = sum(v for n, v in op.items() if ch[n]["credit"])
    if dr != cr:
        raise KaikeiError(f"期首残高: 借方の科目の合計 {dr:,}円 と貸方の科目の合計 {cr:,}円 が合いません")
    return op


def trial_balance(book: dict) -> dict:
    """残高試算表。rows: {code, name, class, opening, debit, credit, closing}（opening・closing は科目の正の向き）。"""
    ch = chart(book)
    op = _opening(book, ch)
    dr: collections.Counter = collections.Counter()
    cr: collections.Counter = collections.Counter()
    for e in entries(book):
        for ln in e["lines"]:
            (dr if ln["side"] == "dr" else cr)[ln["account"]] += ln["amount"]
    used = set(op) | set(dr) | set(cr)
    rows = []
    for name in sorted(used, key=lambda n: (CLASSES.index(ch[n]["class"]), ch[n]["code"].zfill(8), n)):
        a = ch[name]
        move = (cr[name] - dr[name]) if a["credit"] else (dr[name] - cr[name])
        rows.append({"code": a["code"], "name": name, "class": a["class"], "credit": a["credit"],
                     "opening": op.get(name, 0), "debit": dr[name], "credit_amount": cr[name], "closing": op.get(name, 0) + move})
    tot_dr = sum(r["debit"] for r in rows)
    tot_cr = sum(r["credit_amount"] for r in rows)
    sign = lambda r: -r["closing"] if r["credit"] else r["closing"]  # noqa: E731
    return {"rows": rows, "debit_total": tot_dr, "credit_total": tot_cr, "balanced": tot_dr == tot_cr and sum(map(sign, rows)) == 0}


def ledger(book: dict, account: str) -> list[dict]:
    """総勘定元帳（1科目）。行: {date, no, memo, counter（相手科目。複数なら「諸口」）, debit, credit, balance}。"""
    ch = chart(book)
    account = _name(account)
    if account not in ch:
        raise KaikeiError(f"科目「{account}」がありません")
    credit = ch[account]["credit"]
    bal = _opening(book, ch).get(account, 0)
    rows = [{"date": period(book)[0], "no": "", "memo": "前期繰越", "counter": "", "debit": 0, "credit": 0, "balance": bal}]
    for e in entries(book):
        mine = [ln for ln in e["lines"] if ln["account"] == account]
        if not mine:
            continue
        for ln in mine:
            others = sorted({x["account"] for x in e["lines"] if x["side"] != ln["side"]})
            d = ln["amount"] if ln["side"] == "dr" else 0
            c = ln["amount"] if ln["side"] == "cr" else 0
            bal += (c - d) if credit else (d - c)
            rows.append({"date": e["date"], "no": e["no"], "memo": ln["memo"] or e["memo"],
                         "counter": others[0] if len(others) == 1 else "諸口", "debit": d, "credit": c, "balance": bal})
    return rows


def monthly(book: dict) -> dict:
    """損益の科目の月ごとの発生額（科目の正の向き）。{"months": [(年, 月)…], "rows": {科目: {(年, 月): 額}}}"""
    ch = chart(book)
    start, end = period(book)
    months, (y, m) = [], (start.year, start.month)
    while (y, m) <= (end.year, end.month):
        months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    rows: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for e in entries(book):
        for ln in e["lines"]:
            a = ch[ln["account"]]
            if a["class"] in PL_CLASSES:
                v = ln["amount"] if (ln["side"] == "dr") != a["credit"] else -ln["amount"]
                rows[ln["account"]][(e["date"].year, e["date"].month)] += v
    return {"months": months, "rows": {k: dict(v) for k, v in rows.items()}}


# --- 固定資産台帳と減価償却 ---

def depreciation(book: dict) -> dict:
    """固定資産ごとに当期の償却額を計算する。

    assets の1件: name・kind（種類）・method（定額法・定率法・旧定額法・旧定率法）・useful_life・cost（取得価額）・acquired（取得日）、
      in_service（事業の用に供した日）・account（資産の科目。既定は kind から）・book_begin（期首の帳簿価額。当期の取得は省く）、
      prior_excess（前期から繰り越した償却超過額。法人）・revised_cost（定率法の改定取得価額）・amount（償却額を決めて入れるとき）。
    償却額は、amount がなければ償却限度額（法人）・償却費（個人）とする。"""
    from .. import depreciation as dep
    ch = chart(book)
    start, end = period(book)
    individual = (book.get("company") or {}).get("kind") == "個人"
    # 個人の償却費は年（1月1日〜12月31日）の月数で按分する（所得税法施行令第132条）。開業の年も年の初めから数える
    calc_start = datetime.date(end.year, 1, 1) if individual else start
    rows, notes = [], []
    for i, a in enumerate(book.get("assets") or [], 1):
        label = a.get("name") or f"{i}件目"
        if not a.get("method"):
            raise KaikeiError(f"固定資産 {label}: method（償却方法）を入れてください")
        if any(w in (a.get("kind") or "") for w in NON_DEPRECIABLE):
            raise KaikeiError(f"固定資産 {label}: 土地・借地権・建設仮勘定などは減価償却資産ではありません（法人税法第2条第23号・同施行令第13条）")
        cost = _int(a.get("cost"), f"固定資産 {label} の取得価額")
        acquired = _date(a.get("acquired"))
        in_service = _date(a.get("in_service") or acquired)
        if acquired > end:
            raise KaikeiError(f"固定資産 {label}: 取得日が期末より後です")
        account = _name(a.get("account")) or _asset_account(a)
        if account not in ch or ch[account]["class"] != "資産":
            raise KaikeiError(f"固定資産 {label}: 資産の科目「{account}」がありません（account に資産の区分の科目を入れてください）")
        new = acquired >= start
        if new:
            book_begin = cost
        elif a.get("book_begin") is None:
            raise KaikeiError(f"固定資産 {label}: 前期以前に取得した資産は book_begin（期首の帳簿価額）を入れてください")
        else:
            book_begin = _int(a["book_begin"], f"固定資産 {label} の期首帳簿価額")
        prior_excess = 0 if individual else _int(a.get("prior_excess", 0), f"固定資産 {label} の償却超過額")
        if not 0 <= book_begin <= cost or prior_excess < 0 or book_begin + prior_excess > cost:
            raise KaikeiError(f"固定資産 {label}: 期首帳簿価額（＋前期繰越の償却超過額）は0以上・取得価額以下にしてください")
        intangible = dep.is_intangible(a)
        room = max(book_begin - (0 if intangible else 1), 0)        # 帳簿にも備忘価額1円を残す（無形は0円まで）
        life = a.get("useful_life") or a.get("life")
        if life is not None:
            life = _int(life, f"固定資産 {label} の耐用年数")
        args = {**a, "useful_life": life, "cost": cost, "acquired": str(acquired), "in_service": str(in_service),
                "tax_book_begin": book_begin + prior_excess}
        try:
            c = dep.compute(args, calc_start, end, individual=individual)
        except dep.DepreciationError as e:
            if a.get("amount") is None:
                raise KaikeiError(f"固定資産 {label}: {e}（償却額を決めて amount に入れれば仕訳は作れます）") from None
            c = {"limit": None, "basis": f"計算の対象外（{e}）", "months": None, "notes": [], "revised_cost": None}
        if a.get("amount") is not None:
            amount = _int(a["amount"], f"固定資産 {label} の償却額")
            if not 0 <= amount <= room:
                raise KaikeiError(f"固定資産 {label}: 償却額 {amount:,}円 は0以上・{room:,}円（帳簿価額から備忘価額を引いた額）以下にしてください")
        else:
            amount = min(c["limit"], room)
            if amount < c["limit"]:
                notes.append(f"{label}: 帳簿価額が備忘価額に達するので償却額を {amount:,}円 にしました（償却限度額 {c['limit']:,}円）")
        notes += [f"{label}: {n}" for n in c["notes"]]
        if c["limit"] is not None and amount != c["limit"] and a.get("amount") is not None:
            if individual:
                notes.append(f"{label}: 個人の償却費は計算額 {c['limit']:,}円 です（所得税法第49条第1項。任意の額にはできません）")
            elif amount > c["limit"]:
                notes.append(f"{label}: 償却額 {amount:,}円 が償却限度額 {c['limit']:,}円 を超えます（超える分は別表四で加算）")
        rows.append({"name": label, "kind": a.get("kind", ""), "method": a["method"], "useful_life": life,
                     "cost": cost, "acquired": str(acquired), "in_service": str(in_service), "account": account,
                     "book_begin": book_begin if not new else 0, "base": book_begin, "limit": c["limit"], "amount": amount,
                     "book_end": book_begin - amount, "basis": c["basis"], "months": c["months"], "prior_excess": prior_excess,
                     "new": new, "revised_cost": a.get("revised_cost") or c.get("revised_cost"), "intangible": a.get("intangible")})
    return {"rows": rows, "notes": notes, "individual": individual}


def _asset_account(a: dict) -> str:
    kind = a.get("kind", "")
    for words, acc in (("建物附属", "建物附属設備"), ("建物", "建物"), ("構築", "構築物"), ("機械", "機械装置"),
                       ("車両", "車両運搬具"), ("自動車", "車両運搬具"), ("工具", "工具器具備品"), ("器具", "工具器具備品"),
                       ("備品", "工具器具備品"), ("ソフト", "ソフトウェア")):
        if words in kind:
            return acc
    raise KaikeiError(f"固定資産 {a.get('name') or ''}: 種類「{kind}」から資産の科目が決まりません。account に資産の科目を入れてください")


def with_depreciation(book: dict) -> dict:
    """減価償却の仕訳（期末の日付・auto=depreciation）を作り直した帳簿を返す（元の帳簿は変えない）。"""
    d = depreciation(book)
    end = book["period"]["end"]
    kept = [e for e in book.get("entries") or [] if e.get("auto") != AUTO_DEP]
    made = []
    for r in d["rows"]:
        if r["amount"]:
            made.append({"date": end, "memo": f"減価償却費（{r['name']}）", "auto": AUTO_DEP,
                         "lines": [{"side": "dr", "account": "減価償却費", "amount": r["amount"]},
                                   {"side": "cr", "account": r["account"], "amount": r["amount"]}]})
    return {**book, "entries": kept + made}


def red_depreciation(book: dict) -> list[dict]:
    """固定資産台帳を、法人税の入力の depreciation（別表十六(一)(二)）の形にする。"""
    out = []
    for r in depreciation(book)["rows"]:
        row = {"method": r["method"], "kind": r["kind"], "name": r["name"], "useful_life": r["useful_life"], "cost": r["cost"],
               "acquired": r["acquired"], "in_service": r["in_service"], "book_end": r["book_end"], "expensed": r["amount"],
               "prior_excess": r["prior_excess"]}
        for k in ("revised_cost", "intangible"):
            if r.get(k):
                row[k] = r[k]
        out.append(row)
    return out


def asset_check(book: dict) -> list[str]:
    """固定資産台帳の期末帳簿価額の合計と、残高試算表の資産の科目の期末残高を比べる（台帳にない資産は知らせるだけ）。"""
    tb = {r["name"]: r["closing"] for r in trial_balance(book)["rows"]}
    sums: collections.Counter = collections.Counter()
    for r in depreciation(book)["rows"]:
        sums[r["account"]] += r["book_end"]
    out = []
    for acc, v in sums.items():
        if tb.get(acc, 0) != v:
            out.append(f"{acc}: 残高試算表 {tb.get(acc, 0):,}円 と固定資産台帳の期末帳簿価額 {v:,}円 が違います"
                       "（減価償却の仕訳を作っていないか、取得の仕訳・台帳の漏れ）")
    return out


# --- 書き出し ---

def balance_csv(book: dict) -> bytes:
    """会計ソフトの残高試算表と同じ形（科目コード・勘定科目・期末残高）。opentax report --balance にそのまま使える。"""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["科目コード", "勘定科目", "期首残高", "借方金額", "貸方金額", "期末残高"])
    for r in trial_balance(book)["rows"]:
        w.writerow([r["code"], r["name"], r["opening"], r["debit"], r["credit_amount"], r["closing"]])
    return out.getvalue().encode("utf-8")


def trend_csv(book: dict) -> bytes:
    m = monthly(book)
    ch = chart(book)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["科目コード", "勘定科目"] + [f"{y}/{mo:02d}" for y, mo in m["months"]] + ["合計"])
    for name in sorted(m["rows"], key=lambda n: (CLASSES.index(ch[n]["class"]), ch[n]["code"].zfill(8), n)):
        vals = [m["rows"][name].get(ym, 0) for ym in m["months"]]
        w.writerow([ch[name]["code"], name] + vals + [sum(vals)])
    return out.getvalue().encode("utf-8")


def journal_csv(book: dict) -> bytes:
    """仕訳帳（1行1明細。複合仕訳の相手は「諸口」）。opentax.journal でも読める形。"""
    ch = chart(book)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["伝票番号", "伝票日付", "借方科目", "借方科目名", "借方金額", "貸方科目", "貸方科目名", "貸方金額", "摘要"])
    for e in entries(book):
        drs = [x for x in e["lines"] if x["side"] == "dr"]
        crs = [x for x in e["lines"] if x["side"] == "cr"]
        if len(drs) == 1 and len(crs) == 1:
            d, c = drs[0], crs[0]
            w.writerow([e["no"], e["date"].strftime("%Y%m%d"), ch[d["account"]]["code"], d["account"], d["amount"],
                        ch[c["account"]]["code"], c["account"], c["amount"], d["memo"] or e["memo"]])
            continue
        for x in e["lines"]:
            mine = [ch[x["account"]]["code"], x["account"], x["amount"]]
            other = ["", "諸口", x["amount"]]
            row = mine + other if x["side"] == "dr" else other + mine
            w.writerow([e["no"], e["date"].strftime("%Y%m%d")] + row + [x["memo"] or e["memo"]])
    return out.getvalue().encode("utf-8")


def accounts_for_kessan(book: dict):
    """決算書（opentax.kessan.build）に渡す科目残高（red.uchiwake.Account）。"""
    from ..red.uchiwake import Account
    return [Account(r["name"], r["code"], r["closing"]) for r in trial_balance(book)["rows"]]


def class_check(book: dict) -> list[str]:
    """帳簿の区分と、決算書・概況書が科目名から決める区分（red.gaikyo._classify）が違う科目。違えば決算書の並びが変わる。"""
    from ..red import gaikyo as g
    accs = accounts_for_kessan(book)
    cls = g._classify(accs, g.load_mapping(), {})
    ch = chart(book)
    return [f"{a.name}: 帳簿の区分は{ch[a.name]['class']}、決算書の区分は{cls[a] or '不明'}" for a in accs if cls[a] != ch[a.name]["class"]]


def load(path) -> dict:
    book = json.loads(Path(path).read_text(encoding="utf-8"))
    if book.get("format") != FORMAT:
        raise KaikeiError(f"帳簿の形式（format）が {FORMAT} ではありません")
    return book


def dump(book: dict) -> str:
    return json.dumps(book, ensure_ascii=False, indent=1, default=str) + "\n"
