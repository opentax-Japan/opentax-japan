"""不動産等の譲受けの対価の支払調書・不動産等の売買又は貸付けのあっせん手数料の支払調書（及び同合計表）の .xtx（手続 PHS0051）。

帳票: HSZ592（不動産等の譲受けの対価の支払調書 2.0）・HSZ601（不動産等の売買又は貸付けのあっせん手数料の支払調書 6.0）・
HSZ600（給与所得の源泉徴収票等の法定調書合計表 3.0 の「5 不動産等の譲受けの対価」「6 あっせん手数料」の欄）。
欄の書き方は国税庁「令和8年分 給与所得の源泉徴収票等の法定調書の作成と提出の手引」（以下 手引）第6章（27・28ページ）・
第7章（29・30ページ）・第8章 合計表（31・32ページ）・参考（35ページ 金額基準の判定と消費税等）。
- 出す人: 法人と不動産業者である個人（主として建物の賃貸借の代理や仲介を目的とする事業を営む人を除く）。
- 提出範囲: 譲受けの対価は同一の人に対するその年中の支払金額の合計が100万円超、あっせん手数料は15万円超（手引 27・29ページ）。
- 金額基準の判定と支払金額: 原則として消費税等を含める。消費税等が明確に区分されていれば含めなくてよいが、その場合は摘要に消費税等の額（手引 35ページ）。
  入力の amount は消費税等を含む額、tax（任意）はそのうちの消費税等の額。exclude_tax: true のときだけ税抜で判定・記載し、摘要に消費税等の額を書く。
- あっせん手数料を譲受けの支払調書の「あっせんをした者」欄に書いたとき、あっせん手数料の支払調書は省略でき、合計表の6の摘要に
  その人員と支払金額の合計を書く（手引 28ページ ⑩・30ページ 3(1)・32ページ「摘要」欄）。
- 個人番号・法人番号は OpenTax では扱わない（同じ XMLタグが支払を受ける者・あっせんをした者の両方にあり、値で分けられないため）。e-Taxソフトで入れてから送る。
- 給与・報酬などほかの欄の合計表は作らない（給与は payroll/etax.py。同じ年分の合計表は1枚にまとめて出すので、ほかの調書もあるときは注意に出す）。
"""
from __future__ import annotations

import datetime
import re
import unicodedata
from collections import OrderedDict

from ..etax.xsd_layout import load_layout
from ..etax.xtx import XtxError, build_document, build_form, build_it
from .etax import MEDIA_ELECTRONIC, NAMESPACE, PROCEDURE_ID, PROCEDURE_VR, SOFT_NAME, SPEC_SET, SUBMIT_NEW, NO, it_values

FORMAT = "opentax-fudosan-chosho/1"
LIMIT_PURCHASE = 1_000_000   # 譲受けの対価: 100万円を超えるもの（手引 27ページ）
LIMIT_BROKERAGE = 150_000    # あっせん手数料: 15万円を超えるもの（手引 29ページ）
NOT_VOID = "0"               # 無効区分 0: 新規・追加・訂正（手引 ①）


def _date(v) -> datetime.date:
    if isinstance(v, datetime.date):
        return v
    try:
        return datetime.date.fromisoformat(str(v))
    except ValueError:
        raise XtxError(f"日付は YYYY-MM-DD の形で入れてください: {v!r}")


def _qty(v, where: str) -> str | None:
    if v in (None, ""):
        return None
    s = str(v).replace(",", "")
    if not re.fullmatch(r"\d{1,8}(\.\d{1,2})?", s):
        raise XtxError(f"{where}: 数量は0以上の数字（整数8桁・小数2桁まで）で入れてください（単位は unit に）: {v!r}")
    return s


def _unit(u):
    """数量の単位。e-Taxソフトに組み込めない「㎡」は「平方メートル」に。"""
    return None if u in (None, "") else str(u).replace("㎡", "平方メートル").replace("m2", "平方メートル")


def _amount(x: dict, where: str, exclude_tax: bool) -> tuple[int, int]:
    """(記載する支払金額, 摘要に書く消費税等の額)。"""
    if not isinstance(x.get("amount"), int) or isinstance(x.get("amount"), bool) or x["amount"] < 0:
        raise XtxError(f"{where}.amount: 支払金額（消費税等を含む額。円の整数）を入れてください")
    tax = x.get("tax") or 0
    if not isinstance(tax, int) or tax < 0 or tax > x["amount"]:
        raise XtxError(f"{where}.tax: 消費税等の額（円の整数。支払金額以下）を入れてください: {tax!r}")
    if x["amount"] == 0:
        raise XtxError(f"{where}.amount: 支払金額が0円です")
    if exclude_tax:   # 消費税等が明確に区分されている行だけ税抜（土地など tax のない行はそのまま。手引 35ページ）
        return x["amount"] - tax, tax
    return x["amount"], 0


def _norm(s) -> str:
    """同一の人の名寄せ用（全角・半角と空白の違いを除く）。"""
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", str(s)))


def _key(p: dict, where: str) -> tuple[str, str]:
    if not p.get("name") or not p.get("address"):
        raise XtxError(f"{where}: 支払を受ける者の住所（所在地）address と氏名（名称）name を入れてください（契約書等で確認。手引 ②）")
    return _norm(p["address"]), _norm(p["name"])


def _in_year(d, year: int, where: str) -> datetime.date:
    d = _date(d)
    if d.year != year:
        raise XtxError(f"{where}: 支払確定年月日 {d} が {year}年ではありません。{year}年中に支払の確定した金額だけを書きます（手引 28ページ ⑩・30ページ ④）")
    return d


LIMIT_RENT = 150_000        # 不動産の使用料等: 15万円を超えるもの（手引 25ページ）
# 法人に支払う不動産の使用料等は、賃借料を除く権利金・更新料等だけ（手引 25ページ・26ページ 3(1)）
RENT_CORP_INCLUDE = ("権利金", "礼金", "更新料", "承諾料", "名義書換料", "保証金", "敷金")
RENT_CORP_EXCLUDE = ("地代", "家賃", "賃借料", "賃料", "使用料", "駐車", "共益", "管理費")
# 報酬、料金等の提出範囲（手引 23ページの表）。その他＝(6)(7)（弁護士・司法書士・税理士などの報酬を含む）
FEE_LIMITS = {"外交員等": 500_000, "ホステス等": 500_000, "広告宣伝の賞金": 500_000, "その他": 50_000}
FEE_GO = {"外交員等": 4, "ホステス等": 6, "広告宣伝の賞金": 8}   # 所得税法第204条第1項の号（合計表の欄）
MANNERS = ("売買", "競売", "公売", "交換", "収用", "現物出資", "その他")


def calculate(data: dict) -> dict:
    """入力（format: opentax-fudosan-chosho/1）から、支払を受ける者ごとの集計と提出の要否。"""
    if data.get("format") not in (None, FORMAT):
        raise XtxError(f"format は {FORMAT} です: {data.get('format')!r}")
    year = int(data.get("year") or 0)
    if year < 2016:
        raise XtxError("year（年分）を入れてください")
    filer = data.get("filer") or {}
    if any(data.get(k) for k in ("purchases", "rents", "brokerage")) and filer.get("kind") not in ("法人", "不動産業者である個人"):
        raise XtxError("filer.kind: 「法人」か「不動産業者である個人」を入れてください。そのほかの個人は、不動産の使用料等・譲受けの対価・"
                       "あっせん手数料の支払調書を出す人ではありません（手引 25・27・29ページ）")
    ex = bool(data.get("exclude_tax"))
    notes = []

    # 譲受けの対価（同一の人ごとにまとめる。1人1枚）
    sellers: "OrderedDict[tuple, dict]" = OrderedDict()
    for i, t in enumerate(data.get("purchases") or []):
        w = f"purchases[{i}]"
        k = _key(t.get("payee") or {}, f"{w}.payee")
        s = sellers.setdefault(k, {"address": t["payee"]["address"].strip(), "name": t["payee"]["name"].strip(), "payee": t["payee"],
                                   "items": [], "payments": [], "manners": [], "agents": [], "tekiyo": [], "tax": 0})
        if not t.get("items"):
            raise XtxError(f"{w}.items: 物件ごとに種類・所在地・細目・数量・取得年月日・支払金額を入れてください")
        for j, it in enumerate(t["items"]):
            if str(it.get("location") or "").strip() == "支払総額":
                raise XtxError(f"{w}.items[{j}]: 補償金がある場合の「支払総額」の書き方（手引 28ページ ⑧・⑨(4)）には対応していません。e-Taxソフトで作ってください")
            amt, tax = _amount(it, f"{w}.items[{j}]", ex)
            if not it.get("type"):
                raise XtxError(f"{w}.items[{j}].type: 物件の種類（土地・借地権・建物・船舶・航空機など）を入れてください（手引 ③）")
            if not it.get("acquired_on"):
                raise XtxError(f"{w}.items[{j}].acquired_on: 取得年月日（所有権等の移転のあった日）を入れてください（手引 ⑦）")
            if _date(it["acquired_on"]).year != year:
                notes.append(f"{s['name']}: 取得年月日 {it['acquired_on']} が {year}年ではありません。支払金額は {year}年中に支払の確定した金額です（手引 ⑧）")
            s["items"].append({**it, "_amount": amt, "_qty": _qty(it.get("quantity"), f"{w}.items[{j}].quantity")})
            s["tax"] += tax
        manner = t.get("manner")
        if manner not in MANNERS:
            raise XtxError(f"{w}.manner: 譲受けの態様（{'・'.join(MANNERS)}）を入れてください（手引 28ページ ⑨(1)）。その他のときは tekiyo に態様を")
        s["manners"].append(manner)
        if manner in ("交換", "その他") and not t.get("tekiyo"):
            what = "相手方に交付した資産の種類・所在地・数量等" if manner == "交換" else "譲受けの態様"
            raise XtxError(f"{w}.tekiyo: {manner}のときは摘要に{what}を入れてください（手引 28ページ ⑨(1)(3)）")
        if manner == "売買":
            pays = t.get("payments") or []
            if not pays:
                raise XtxError(f"{w}.payments: 売買のときは摘要に代金の支払年月日・支払方法・支払金額を書きます（手引 28ページ ⑨(2)）")
            for j, pay in enumerate(pays):
                if not pay.get("date") or not pay.get("method") or not isinstance(pay.get("amount"), int) or isinstance(pay.get("amount"), bool):
                    raise XtxError(f"{w}.payments[{j}]: 支払年月日 date・支払方法 method（現金・小切手・手形・振込など）・支払金額 amount を入れてください")
            paid = sum(x["amount"] for x in pays)
            listed = sum(int(it["amount"]) for it in t["items"])
            if paid != listed:
                notes.append(f"{s['name']}: 代金の支払の計 {paid:,}円と支払金額 {listed:,}円が違います（未払・手付金の扱いを確かめてください）")
            s["payments"] += pays
        if t.get("tekiyo"):
            s["tekiyo"].append(t["tekiyo"])
        if t.get("agent"):
            s["agents"].append(t["agent"])
    def agents(s):
        merged: "OrderedDict[tuple, dict]" = OrderedDict()   # 同じあっせんをした者への手数料は合わせて1人分
        for a in s["agents"]:
            ak = _key(a, f"{s['name']}: agent")
            if not a.get("fee_date"):
                raise XtxError(f"{s['name']}: agent.fee_date（あっせん手数料の支払確定年月日）を入れてください（手引 ⑩）")
            d = _in_year(a["fee_date"], year, f"{s['name']}: agent.fee_date")
            amt, tax = _amount(a, f"{s['name']}: agent", ex)
            m = merged.setdefault(ak, {**a, "address": a["address"].strip(), "name": a["name"].strip(), "_amount": 0, "_tax": 0, "_date": d})
            m["_amount"] += amt
            m["_tax"] += tax
            m["_date"] = max(m["_date"], d)
        if len(merged) > 1:
            raise XtxError(f"{s['name']}: あっせんをした者は1人分しか書けません。2人以上はあっせん手数料の支払調書（brokerage）で出してください")
        return list(merged.values())

    purchases = []
    for k, s in sellers.items():
        s["agents"] = agents(s)
        if len(s["items"]) > 3:
            raise XtxError(f"{s['name']}: 物件が {len(s['items'])} 行あります。e-Tax の明細は3行までです。物件の種類ごとにまとめてください")
        total = sum(it["_amount"] for it in s["items"])
        purchases.append({**s, "total": total, "submit": total > LIMIT_PURCHASE})

    # 不動産の使用料等（同一の人ごとにまとめる。手引 第5章）
    owners: "OrderedDict[tuple, dict]" = OrderedDict()
    for i, t in enumerate(data.get("rents") or []):
        w = f"rents[{i}]"
        payee = t.get("payee") or {}
        k = _key(payee, f"{w}.payee")
        if payee.get("kind") not in ("個人", "法人"):
            raise XtxError(f"{w}.payee.kind: 支払を受ける者が「個人」か「法人」（人格のない社団等を含む）かを入れてください（手引 25ページ）")
        o = owners.setdefault(k, {"address": payee["address"].strip(), "name": payee["name"].strip(), "payee": payee, "kind": payee["kind"],
                                  "rows": [], "agents": [], "tekiyo": [], "tax": 0})
        if o["kind"] != payee["kind"]:
            raise XtxError(f"{o['name']}: 個人か法人かが行によって違います")
        if not t.get("rows"):
            raise XtxError(f"{w}.rows: 区分（地代・家賃・権利金・更新料など）・物件の所在地・細目・計算の基礎・支払金額を入れてください")
        for j, r in enumerate(t["rows"]):
            if not r.get("kubun"):
                raise XtxError(f"{w}.rows[{j}].kubun: 区分（地代・家賃・権利金・更新料・承諾料・名義書換料など）を入れてください（手引 26ページ ③）")
            if payee["kind"] == "法人":
                # 法人に支払う不動産の使用料等は、賃借料を除く権利金・更新料等だけ（手引 25ページ）。chinshakuryo で明示もできる
                flag = r.get("chinshakuryo")
                if flag is None:
                    if any(x in r["kubun"] for x in RENT_CORP_INCLUDE):
                        flag = False
                    elif any(x in r["kubun"] for x in RENT_CORP_EXCLUDE):
                        flag = True
                    else:
                        raise XtxError(f"{w}.rows[{j}]: 法人への「{r['kubun']}」が賃借料（出さない）か権利金・更新料等（出す）か決められません。"
                                       "chinshakuryo: true/false を入れてください（手引 25ページ）")
                if flag:
                    notes.append(f"{o['name']}: 法人への{r['kubun']}（賃借料）は支払調書の対象外なので除きました（手引 25ページ）")
                    continue
            if any(x in r["kubun"] for x in ("保証金", "敷金")):
                notes.append(f"{o['name']}: {r['kubun']}は返還を要しない部分（月や年の経過で返還不要になる部分を含む）だけが使用料等です（手引 26ページ 3(1)イ）")
            amt, tax = _amount(r, f"{w}.rows[{j}]", ex)
            o["rows"].append({**r, "_amount": amt})
            o["tax"] += tax
        if t.get("tekiyo"):
            o["tekiyo"].append(t["tekiyo"])
        if t.get("agent"):
            o["agents"].append(t["agent"])
    rents, rents_excluded = [], []
    for k, o in owners.items():
        o["agents"] = agents(o)
        rows: "OrderedDict[tuple, dict]" = OrderedDict()   # 「区分」欄の支払内容ごと（手引 26ページ ⑦）
        for r in o["rows"]:
            x = rows.setdefault((r["kubun"], _norm(r.get("location") or ""), r.get("detail")), {**r, "_amount": 0})
            if (x.get("basis") or "") != (r.get("basis") or ""):
                raise XtxError(f"{o['name']}: 同じ区分・物件の行の「計算の基礎」が違います（{x.get('basis')!r}・{r.get('basis')!r}）。"
                               "年中の賃借期間・単位当たり賃借料などを1行にまとめて入れてください（手引 26ページ ⑥）")
            x["_amount"] += r["_amount"]
        if len(rows) > 5:
            raise XtxError(f"{o['name']}: 使用料等の明細が {len(rows)} 行あります。e-Tax の明細は5行までです")
        if not rows:
            rents_excluded.append({**o, "submit": False})   # あっせんをした者の手数料はあっせん手数料の支払調書で判定する
            continue
        total = sum(r["_amount"] for r in rows.values())
        rents.append({**o, "rows": list(rows.values()), "total": total, "submit": total > LIMIT_RENT})

    # あっせん手数料（譲受け・使用料の支払調書の「あっせんをした者」欄に書いたものは省略）。
    # 支払調書は取引（入力の1件）ごとに1枚、提出範囲は同一の人の年中の合計で判定する（手引 29ページ）
    brokers: "OrderedDict[tuple, dict]" = OrderedDict()
    omitted = []

    def broker(k, payee):
        return brokers.setdefault(k, {"address": payee["address"].strip(), "name": payee["name"].strip(), "payee": payee, "slips": []})
    for kubun, docs in (("譲受け", purchases), ("借受け", rents + rents_excluded)):
        for p in docs:
            for a in p["agents"]:
                k = _key(a, f"{p['name']}: agent")
                if p["submit"]:
                    omitted.append((k, a["_amount"]))
                else:
                    # 譲受け・使用料の支払調書を出さないときは、あっせん手数料の支払調書で判定する
                    broker(k, a)["slips"].append({"rows": [{"kubun": kubun, "date": a["_date"], "_amount": a["_amount"]}],
                                                  "properties": [], "tekiyo": None, "tax": a["_tax"]})
    for i, t in enumerate(data.get("brokerage") or []):
        w = f"brokerage[{i}]"
        k = _key(t.get("payee") or {}, f"{w}.payee")
        if not t.get("rows"):
            raise XtxError(f"{w}.rows: 区分・支払確定年月日・支払金額を入れてください")
        if len(t["rows"]) > 2 or len(t.get("properties") or []) > 2:
            raise XtxError(f"{w}: あっせん手数料の支払調書の区分・物件は1枚に2行までです。取引ごとに分けて入れてください")
        slip = {"rows": [], "properties": [], "tekiyo": t.get("tekiyo"), "tax": 0}
        for j, r in enumerate(t["rows"]):
            amt, tax = _amount(r, f"{w}.rows[{j}]", ex)
            if r.get("kubun") not in ("譲渡", "譲受け", "貸付け", "借受け"):
                raise XtxError(f"{w}.rows[{j}].kubun: 区分は 譲渡・譲受け・貸付け・借受け のどれかです（手引 30ページ ③）")
            if not r.get("date"):
                raise XtxError(f"{w}.rows[{j}].date: 支払確定年月日を入れてください")
            slip["rows"].append({**r, "date": _in_year(r["date"], year, f"{w}.rows[{j}].date"), "_amount": amt})
            slip["tax"] += tax
        for j, pr in enumerate(t.get("properties") or []):
            slip["properties"].append({**pr, "_qty": _qty(pr.get("quantity"), f"{w}.properties[{j}].quantity")})
        broker(k, t["payee"])["slips"].append(slip)
    brokerage = []
    for k, b in brokers.items():
        total = sum(r["_amount"] for s in b["slips"] for r in s["rows"])
        # 15万円の判定は同一の人に対する年中の合計。「あっせんをした者」欄に書いて省略した分も足す（手引 29ページ・30ページ 3(1)）
        year_total = total + sum(a for ok, a in omitted if ok == k)
        brokerage.append({**b, "total": total, "submit": year_total > LIMIT_BROKERAGE})

    # 報酬、料金、契約金及び賞金（手引 第4章）
    payees: "OrderedDict[tuple, dict]" = OrderedDict()
    for i, t in enumerate(data.get("fees") or []):
        w = f"fees[{i}]"
        payee = t.get("payee") or {}
        k = _key(payee, f"{w}.payee")
        if payee.get("kind") not in ("個人", "個人以外"):
            raise XtxError(f"{w}.payee.kind: 支払を受ける者が「個人」か「個人以外」（法人等）かを入れてください（合計表の人員の欄。手引 32ページ）")
        cls = t.get("class") or "その他"
        if cls not in FEE_LIMITS:
            raise XtxError(f"{w}.class: 提出範囲の区分は {'・'.join(FEE_LIMITS)} のどれかです（手引 23ページ）。"
                           "競馬の賞金・社会保険診療報酬支払基金が支払う診療報酬・174条10号の賞金には対応していません")
        try:
            go = int(t.get("go") or FEE_GO.get(cls) or 0)
        except (TypeError, ValueError):
            go = 0
        if go not in range(1, 9) or (cls in FEE_GO and go != FEE_GO[cls]):
            raise XtxError(f"{w}.go: 所得税法第204条第1項の号（1〜8。弁護士・司法書士・税理士などは2号）を入れてください"
                           + (f"。{cls}は{FEE_GO[cls]}号です" if cls in FEE_GO else ""))
        # 号と提出範囲の区分の食い違い（手引 23ページの表）
        if go == 3:
            raise XtxError(f"{w}: 診療報酬（3号）には対応していません（提出範囲・公共法人等の扱いが別。手引 23ページ (4)）")
        if go == 6 and cls != "ホステス等":
            raise XtxError(f"{w}: 6号はホステス等の報酬で、提出範囲は50万円超です。class: ホステス等 を入れてください（手引 23ページ (2)）")
        if go == 8 and cls != "広告宣伝の賞金":
            raise XtxError(f"{w}: 8号の賞金は、広告宣伝の賞金（class: 広告宣伝の賞金）だけに対応しています。馬主が受ける競馬の賞金は止めます（手引 23ページ (3)(5)）")
        if go == 4 and not t.get("class"):
            raise XtxError(f"{w}: 4号は 外交員・集金人・検針人・プロボクサー（class: 外交員等、50万円超）か、"
                           "プロ野球の選手など（class: その他、5万円超）かを class に入れてください（手引 23ページ (1)(6)）")
        if not t.get("category"):
            raise XtxError(f"{w}.category: 区分（報酬、料金等の名称。例 司法書士報酬・原稿料）を入れてください（手引 24ページ ③）")
        amt, tax = _amount(t, w, ex)
        withheld = t.get("withheld")
        if not isinstance(withheld, int) or isinstance(withheld, bool) or withheld < 0 or withheld > amt:
            raise XtxError(f"{w}.withheld: 源泉徴収税額（所得税及び復興特別所得税の合計。円の整数・支払金額以下）を入れてください。"
                           "源泉徴収しないときは0（手引 24ページ ⑥）")
        if payee["kind"] == "個人" and withheld == 0 and not t.get("tekiyo"):
            notes.append(f"{payee['name'].strip()}: 個人への報酬で源泉徴収税額が0円です。源泉徴収を要しない人なら摘要（tekiyo）にその旨を書きます（手引 24ページ ⑦(5)）")
        unpaid, unpaid_tax = t.get("unpaid", 0), t.get("unpaid_withheld", 0)
        for name, x in (("unpaid", unpaid), ("unpaid_withheld", unpaid_tax)):
            if not isinstance(x, int) or isinstance(x, bool) or x < 0:
                raise XtxError(f"{w}.{name}: 未払の内書は0以上の円の整数で入れてください: {x!r}")
        if unpaid > amt or unpaid_tax > withheld:
            raise XtxError(f"{w}: 未払の内書（unpaid・unpaid_withheld）が支払金額・源泉徴収税額より大きいです")
        f = payees.setdefault(k, {"address": payee["address"].strip(), "name": payee["name"].strip(), "payee": payee, "kind": payee["kind"],
                                  "rows": OrderedDict(), "classes": set(), "tekiyo": [], "tax": 0})
        if f["kind"] != payee["kind"]:
            raise XtxError(f"{f['name']}: 個人か個人以外かが行によって違います")
        x = f["rows"].setdefault((t["category"], t.get("detail"), go, cls), {"category": t["category"], "detail": t.get("detail"), "go": go, "cls": cls,
                                                                           "_amount": 0, "withheld": 0, "unpaid": 0, "unpaid_withheld": 0,
                                                                           "tax": 0, "tekiyo": []})
        x["_amount"] += amt
        x["withheld"] += withheld
        x["unpaid"] += unpaid
        x["unpaid_withheld"] += unpaid_tax
        f["classes"].add(cls)
        x["tax"] += tax          # 摘要の消費税等・摘要は行（区分）ごとに持ち、調書に書く行の分だけ書く（手引 35ページ・24ページ ⑦）
        if t.get("tekiyo"):
            x["tekiyo"].append(t["tekiyo"])
    fees = []
    for k, f in payees.items():
        rows = list(f["rows"].values())
        over_rows = [r for r in rows if sum(x["_amount"] for x in rows if x["cls"] == r["cls"]) > FEE_LIMITS[r["cls"]]]
        if len(over_rows) > 6:
            raise XtxError(f"{f['name']}: 報酬の明細が {len(rows)} 行あります。e-Tax の明細は6行までです")
        total = sum(r["_amount"] for r in rows)
        # 提出範囲（手引 23ページの表）: 区分ごとに同一の人の年中の合計で判定し、超えた区分の行だけ支払調書に書く
        over = {c for c in f["classes"] if sum(r["_amount"] for r in rows if r["cls"] == c) > FEE_LIMITS[c]}
        sub_rows = [r for r in rows if r["cls"] in over]
        fees.append({**f, "rows": rows, "sub_rows": sub_rows, "total": total, "withheld": sum(r["withheld"] for r in rows),
                     "sub_total": sum(r["_amount"] for r in sub_rows), "sub_withheld": sum(r["withheld"] for r in sub_rows),
                     "submit": bool(sub_rows)})

    notes.append("支払を受ける者・あっせんをした者・支払者のマイナンバー又は法人番号は入れていません。e-Taxソフトで入れてから送ってください（手引 ②⑪）")
    if data.get("other_returns"):
        notes.append("給与・報酬などほかの法定調書もあるときは、合計表は1枚にまとめます。e-Taxソフトでほかの欄を足してください")
    return {"input": data, "year": year, "purchases": purchases, "rents": rents, "brokerage": brokerage, "fees": fees,
            "omitted": omitted, "exclude_tax": ex, "notes": notes}


def _wareki(d) -> str:
    from ..etax.xtx import ERA_NAMES, to_wareki
    w = to_wareki(_date(d))
    return f"{ERA_NAMES[w['era']]}{w['yy']}年{w['mm']}月{w['dd']}日"


def purchase_values(p: dict, year: int, exclude_tax: bool) -> dict:
    items = p["items"]
    v = {"FYB00000": NOT_VOID, "FYD00010": p["address"], "FYD00020": p["name"],
         "FYE00010": [it["type"] for it in items], "FYE00020": [it.get("location") for it in items],
         "FYE00030": [it.get("detail") for it in items], "FYE00040": [it["_qty"] for it in items],
         "FYE00050": [_unit(it.get("unit")) for it in items], "FYE00060": [_date(it["acquired_on"]) for it in items],
         "FYE00070": [it["_amount"] for it in items]}
    tekiyo = ["・".join(OrderedDict.fromkeys(p["manners"]))]                # ⑨(1) 譲受けの態様
    for pay in p["payments"]:                                            # ⑨(2) 支払年月日・支払方法・支払金額
        tekiyo.append(f"{_wareki(pay['date'])}{pay.get('method') or ''}{int(pay['amount']):,}円")
    if exclude_tax and p["tax"]:
        tekiyo.append(f"消費税等{p['tax']:,}円")
    if exclude_tax and p["agents"] and p["agents"][0]["_tax"]:
        tekiyo.append(f"あっせん手数料の消費税等{p['agents'][0]['_tax']:,}円")   # 手引 35ページ
    tekiyo += p["tekiyo"]
    v["FYF00000"] = "　".join(tekiyo)
    if p["agents"]:
        a = p["agents"][0]
        v.update({"FYG00010": a["address"], "FYG00020": a["name"], "FYG00040": a["_date"], "FYG00050": a["_amount"]})
    return v


def brokerage_values(b: dict, s: dict, exclude_tax: bool) -> dict:
    """あっせん手数料の支払調書1枚（b: 支払を受ける者、s: その取引）。"""
    props = s["properties"]
    v = {"EAB00000": NOT_VOID, "AAD00010": b["address"], "AAD00020": b["name"],
         "EAE00010": [r["kubun"] for r in s["rows"]], "EAE00020": [r["date"] for r in s["rows"]],
         "EAE00030": [r["_amount"] for r in s["rows"]]}
    if props:
        v.update({"EAF00010": [x.get("type") for x in props], "EAF00020": [x.get("location") for x in props],
                  "EAF00030": [x["_qty"] for x in props], "EAF00040": [_unit(x.get("unit")) for x in props],
                  "EAF00050": [x.get("price") for x in props]})
    tekiyo = []
    if exclude_tax and s["tax"]:
        tekiyo.append(f"消費税等{s['tax']:,}円")
    if s.get("tekiyo"):
        tekiyo.append(s["tekiyo"])
    if tekiyo:
        v["EAG00000"] = "　".join(tekiyo)
    return v


def rent_values(o: dict, exclude_tax: bool) -> dict:
    rows = o["rows"]
    v = {"DWB00000": NOT_VOID, "AAD00010": o["address"], "AAD00020": o["name"],
         "DWE00010": [r["kubun"] for r in rows], "DWE00020": [r.get("location") for r in rows],
         "DWE00030": [r.get("detail") for r in rows], "DWE00040": [r.get("basis") for r in rows],
         "DWE00050": [r["_amount"] for r in rows]}
    tekiyo = []
    if exclude_tax and o["tax"]:
        tekiyo.append(f"消費税等{o['tax']:,}円")
    if exclude_tax and o["agents"] and o["agents"][0]["_tax"]:
        tekiyo.append(f"あっせん手数料の消費税等{o['agents'][0]['_tax']:,}円")
    tekiyo += o["tekiyo"]
    if tekiyo:
        v["DWF00000"] = "　".join(tekiyo)
    if o["agents"]:
        a = o["agents"][0]
        v.update({"DWG00010": a["address"], "DWG00020": a["name"], "DWG00030": a["_date"], "DWG00040": a["_amount"]})
    return v


def fee_values(f: dict, exclude_tax: bool) -> dict:
    rows = f["sub_rows"]
    v = {"ECB00000": NOT_VOID, "AAD00010": f["address"], "AAD00020": f["name"],
         "ECE00010": [r["category"] for r in rows], "ECE00020": [r.get("detail") for r in rows],
         "ECE00040": [r["unpaid"] or None for r in rows], "ECE00050": [r["_amount"] for r in rows],
         "ECE00070": [r["unpaid_withheld"] or None for r in rows], "ECE00080": [r["withheld"] for r in rows]}
    tekiyo = []
    tax = sum(r["tax"] for r in rows)
    if exclude_tax and tax:
        tekiyo.append(f"消費税等{tax:,}円")
    for r in rows:
        tekiyo += r["tekiyo"]
    if tekiyo:
        v["ECF00000"] = "　".join(OrderedDict.fromkeys(tekiyo))
    return v


# 合計表3の号ごとの欄（人員 個人・個人以外、支払金額、源泉徴収税額）
FEE_TOTAL_TAGS = {1: ("BLK00040", "BLK00050", "BLK00060", "BLK00070"), 2: ("BLK00100", "BLK00110", "BLK00120", "BLK00130"),
                  3: ("BLK00160", "BLK00170", "BLK00180", "BLK00190"), 4: ("BLK00220", "BLK00230", "BLK00240", "BLK00250"),
                  5: ("BLK00280", "BLK00290", "BLK00300", "BLK00310"), 6: ("BLK00340", "BLK00350", "BLK00360", "BLK00370"),
                  7: ("BLK00400", "BLK00410", "BLK00420", "BLK00430"), 8: ("BLK00460", "BLK00470", "BLK00480", "BLK00490")}


def total_values(c: dict, filer: dict) -> dict:
    """合計表の5（譲受けの対価）・6（あっせん手数料）。Ⓐはその年に支払の確定した総額、Ⓑはそのうち支払調書を出すもの（手引 32ページ）。"""
    pu, br = c["purchases"], c["brokerage"]
    v = {"BLB00000": SUBMIT_NEW, "BLP00000": NO}
    fe = c.get("fees") or []
    if fe:
        # 3 報酬: 号ごとに実人員（個人・個人以外）・支払金額・源泉徴収税額。Ⓐ計は実人員、Ⓑは支払調書を出すもの（手引 32ページ）
        for go, (ti, tc, ta, tw) in FEE_TOTAL_TAGS.items():
            ppl = [(f, [r for r in f["rows"] if r["go"] == go]) for f in fe]
            ppl = [(f, rs) for f, rs in ppl if rs]
            if not ppl:
                continue
            nind = sum(1 for f, _ in ppl if f["kind"] == "個人")
            if nind:
                v[ti] = nind
            if len(ppl) - nind:
                v[tc] = len(ppl) - nind
            v[ta] = sum(r["_amount"] for _, rs in ppl for r in rs)
            v[tw] = sum(r["withheld"] for _, rs in ppl for r in rs)
        ind = [f for f in fe if f["kind"] == "個人"]
        if ind:
            v["BLK00530"] = len(ind)
        if len(fe) - len(ind):
            v["BLK00550"] = len(fe) - len(ind)
        v["BLK00560"], v["BLK00570"] = sum(f["total"] for f in fe), sum(f["withheld"] for f in fe)
        sub = [f for f in fe if f["submit"]]
        if sub:
            si = sum(1 for f in sub if f["kind"] == "個人")
            if si:
                v["BLK00600"] = si
            if len(sub) - si:
                v["BLK00610"] = len(sub) - si
            v["BLK00620"], v["BLK00630"] = sum(f["sub_total"] for f in sub), sum(f["sub_withheld"] for f in sub)
    re_ = c.get("rents") or []
    if re_:
        sub = [o for o in re_ if o["submit"]]
        v.update({"BLL00020": len(re_), "BLL00030": sum(o["total"] for o in re_),
                  "BLL00050": len(sub), "BLL00060": sum(o["total"] for o in sub)})
    if pu:
        sub = [p for p in pu if p["submit"]]
        v.update({"BLM00020": len(pu), "BLM00030": sum(p["total"] for p in pu),
                  "BLM00050": len(sub), "BLM00060": sum(p["total"] for p in sub)})
    if br:
        sub = [b for b in br if b["submit"]]
        v.update({"BLN00020": len(br), "BLN00030": sum(b["total"] for b in br),
                  "BLN00050": len(sub), "BLN00060": sum(b["total"] for b in sub)})
    if c["omitted"]:
        # あっせん手数料の支払調書を省略したものの人員と支払金額の合計（手引 32ページ「摘要」欄。記載例「外１人650,000」）
        people = len({k for k, _ in c["omitted"]})
        v["BLN00070"] = f"外{people}人{sum(a for _, a in c['omitted']):,}"
    # 提出媒体は出す法定調書の種類ごと（手引 32ページ「提出媒体」欄。3報酬・4使用・5譲受・6斡旋）。出さない種類は書かない
    for tag, docs in (("BLG00030", fe), ("BLG00040", re_), ("BLG00050", pu), ("BLG00060", br)):
        if any(d["submit"] for d in docs):
            v[tag] = MEDIA_ELECTRONIC
    if filer.get("business"):
        v["BLF00090"] = filer["business"]
    if filer.get("name_kana"):
        v["BLF00030"] = filer["name_kana"]
    if filer.get("representative"):
        v["BLF00070"] = filer["representative"]
    return v


def build_xtx(c: dict, zeimusho_xsd: bytes, today: datetime.date, submitted_on: datetime.date | None = None) -> bytes:
    """提出範囲に入る支払調書（使用料・譲受け・あっせん・報酬）と合計表を1つの .xtx に。"""
    filer = c["input"]["filer"]
    iv = it_values(filer, c["year"], zeimusho_xsd, submitted_on)
    if filer.get("tel"):
        iv["NOZEISHA_TEL"] = filer["tel"]
    it, it_ids = build_it(load_layout(SPEC_SET, f"IT-{PROCEDURE_ID}"), iv, {})
    preparer = filer.get("preparer") or filer["name"]
    forms, n = [], 0
    for p in c["purchases"]:
        if p["submit"]:
            n += 1
            attrs = {"id": f"HSZ592-{n}", "page": str(n), "softNM": SOFT_NAME, "sakuseiNM": preparer, "sakuseiDay": today.isoformat()}
            forms.append(("HSZ592", build_form(load_layout(SPEC_SET, "HSZ592"), purchase_values(p, c["year"], c["exclude_tax"]), it_ids, attrs)))
    n = 0
    for o in c.get("rents") or []:
        if o["submit"]:
            n += 1
            attrs = {"id": f"HSZ581-{n}", "page": str(n), "softNM": SOFT_NAME, "sakuseiNM": preparer, "sakuseiDay": today.isoformat()}
            forms.append(("HSZ581", build_form(load_layout(SPEC_SET, "HSZ581"), rent_values(o, c["exclude_tax"]), it_ids, attrs)))
    n = 0
    for b in c["brokerage"]:
        for s in (b["slips"] if b["submit"] else []):
            n += 1
            attrs = {"id": f"HSZ601-{n}", "page": str(n), "softNM": SOFT_NAME, "sakuseiNM": preparer, "sakuseiDay": today.isoformat()}
            forms.append(("HSZ601", build_form(load_layout(SPEC_SET, "HSZ601"), brokerage_values(b, s, c["exclude_tax"]), it_ids, attrs)))
    n = 0
    for f in c.get("fees") or []:
        if f["submit"]:
            n += 1
            attrs = {"id": f"HSZ610-{n}", "page": str(n), "softNM": SOFT_NAME, "sakuseiNM": preparer, "sakuseiDay": today.isoformat()}
            forms.append(("HSZ610", build_form(load_layout(SPEC_SET, "HSZ610"), fee_values(f, c["exclude_tax"]), it_ids, attrs)))
    attrs = {"id": "HSZ600-1", "page": "1", "softNM": SOFT_NAME, "sakuseiNM": preparer, "sakuseiDay": today.isoformat()}
    forms.append(("HSZ600", build_form(load_layout(SPEC_SET, "HSZ600"), total_values(c, filer), it_ids, attrs)))
    order = ["HSZ581", "HSZ592", "HSZ601", "HSZ610", "HSZ600"]
    forms.sort(key=lambda x: order.index(x[0]))   # 安定ソート（同じ帳票の中の順は保つ）
    return build_document(PROCEDURE_ID, PROCEDURE_VR, it, [el for _, el in forms], NAMESPACE)
