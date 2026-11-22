"""OpenTax YELLOW: インボイス・レシート・領収書の QR（opentax-receipt/1。DESIGN §36）。

発行する側は書類に QR を刷り、受け取った側は写真の文字を読まずに中身を取り込む。QR は紙・PDF の書類の補助で、
書類として有効なのは印字のほう。QR の中身は UTF-8 の JSON（短いキー）。

  v     "opentax-receipt/1"
  kind  請求書・領収書・レシート など（自由。表示用）
  iss   発行者名　reg 登録番号（T＋13桁。適格請求書発行事業者でなければ書かない）
  no    書類の番号　date 書類の日付（YYYY-MM-DD）　to 宛名（レシートは省いてよい）
  ref   領収書のとき、入金の元の請求書の番号（受け取った側が請求書と領収書を二重に取り込まないため）
  total 合計（incl が 1 なら税込）　incl 1＝金額は税込、0＝税抜
  rates 税率ごとの [税率%, 合計（incl に従う）, 消費税額等]（軽減税率は 8、標準税率は 10。非課税・不課税の額は入れられない）
  items 明細 [取引日 YYYY-MM-DD か "", 内容, 金額 か null, 税率%（省略可）]
  items_omitted 1＝QR に入りきらず明細を省いた

記載事項の考え方は、消費税法第57条の4第1項（適格請求書）・第2項（適格簡易請求書）。
第1項: 発行者名と登録番号・取引年月日・取引の内容（軽減対象はその旨）・税率ごとの合計と適用税率・税率ごとの消費税額等・宛名。
第2項（小売業など）: 宛名は要らず、消費税額等か適用税率のどちらかでよい。
QR だけでは記載事項が欠けることがある（items を省いたとき内容・取引年月日が無い。まとめ請求の期間の項目は無い）。
返還インボイス（第3項）・マイナスの金額は対象外。
出典: e-Gov 法令検索 消費税法 https://laws.e-gov.go.jp/law/363AC0000000108 （2026-11-22 確認）。
国の電子レシートの標準（経済産業省「標準電子レシート フォーマット仕様書」、ARTS Digital Receipt 準拠）は
サーバー経由の連携の形で、QR 1つに収める形ではない。項目の対応づけは将来の課題（DESIGN §36）。
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from fractions import Fraction

FORMAT = "opentax-receipt/1"
MAX_BYTES = 330          # 型番13-M（25mm 角で1マス約0.36mm）に収まる目安。超えたら明細を後ろから省く
RATES = (8, 10)


class ReceiptError(ValueError):
    pass


def _date(v, where, empty_ok=False):
    if empty_ok and v in ("", None):
        return ""
    if not isinstance(v, str) or not re.fullmatch(r"(19|20)[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])", v):
        raise ReceiptError(f"{where}: 日付は YYYY-MM-DD で書いてください: {v!r}")
    return v


def _int(v, where, null_ok=False):
    if null_ok and v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int):
        raise ReceiptError(f"{where}: 金額は整数（円）で書いてください: {v!r}")
    return v


def validate(d: dict) -> dict:
    """形を確かめ、そのまま返す。形が違えば ReceiptError。"""
    if not isinstance(d, dict) or d.get("v") != FORMAT:
        raise ReceiptError(f"{FORMAT} の QR ではありません")
    for k in ("iss", "no"):
        if not isinstance(d.get(k), str) or not d[k].strip():
            raise ReceiptError(f"{k} がありません")
    if "reg" in d and not re.fullmatch(r"T[0-9]{13}", str(d["reg"])):
        raise ReceiptError(f"登録番号は T＋13桁です: {d['reg']!r}")
    _date(d.get("date"), "date")
    _int(d.get("total"), "total")
    if isinstance(d.get("incl"), bool) or d.get("incl", 1) not in (0, 1):
        raise ReceiptError("incl は 1（税込）か 0（税抜）です")
    rates = d.get("rates")
    if not isinstance(rates, list) or not rates:
        raise ReceiptError("rates（税率ごとの合計と消費税額）がありません")
    seen = set()
    for i, r in enumerate(rates):
        if not (isinstance(r, list) and len(r) == 3 and r[0] in RATES):
            raise ReceiptError(f"rates[{i}] は [税率(8か10), 合計, 消費税額] です: {r!r}")
        if r[0] in seen:
            raise ReceiptError(f"rates に税率 {r[0]}% が2回あります")
        seen.add(r[0])
        _int(r[1], f"rates[{i}] の合計")
        _int(r[2], f"rates[{i}] の消費税額等")
        if r[1] < 0 or r[2] < 0:
            raise ReceiptError("マイナスの金額（返還インボイス）は対象外です")
        # 消費税額等は税率ごとの合計から1回だけ計算する（法第57条の4第1項第5号・令第70条の10）。端数の処理の仕方は定めがないので ±1円未満を許す
        exact = Fraction(r[1] * r[0], (100 + r[0]) if d.get("incl", 1) else 100)
        if abs(r[2] - exact) >= 1:
            raise ReceiptError(f"rates[{i}] の消費税額等 {r[2]:,} が、{r[0]}％の合計 {r[1]:,} から計算した額（約 {float(exact):,.0f}）と合いません")
    if sum(r[1] for r in rates) != d["total"]:
        raise ReceiptError(f"rates の合計 {sum(r[1] for r in rates):,} が total {d['total']:,} と合いません")
    for i, it in enumerate(d.get("items") or []):
        if not (isinstance(it, list) and len(it) in (3, 4)):
            raise ReceiptError(f"items[{i}] は [取引日, 内容, 金額(, 税率)] です: {it!r}")
        _date(it[0], f"items[{i}] の取引日", empty_ok=True)
        _int(it[2], f"items[{i}] の金額", null_ok=True)
        if len(it) == 4 and it[3] not in RATES:
            raise ReceiptError(f"items[{i}] の税率は 8 か 10 です: {it[3]!r}")
    return d


def dumps(d: dict) -> str:
    """QR に入れる文字列（区切りの空白なし）。"""
    return json.dumps(d, ensure_ascii=False, separators=(",", ":"))


def make(iss: str, no: str, date: str, rates: list, *, kind: str = "領収書", reg: str | None = None,
         to: str | None = None, ref: str | None = None, incl: int = 1, items: list | None = None,
         max_bytes: int = MAX_BYTES) -> dict:
    """QR の中身を作る。rates は [[税率, 合計, 消費税額等], ...]。明細が max_bytes を超えたら後ろから省く。"""
    d = {"v": FORMAT, "kind": kind, "iss": iss}
    if reg:
        d["reg"] = reg
    d.update({"no": no, "date": date})
    if to:
        d["to"] = to
    if ref:
        d["ref"] = ref
    d.update({"total": sum(r[1] for r in rates), "incl": incl, "rates": [list(r) for r in rates]})
    if items:
        d["items"] = [list(x) for x in items]
        while d["items"] and len(dumps(d).encode("utf-8")) > max_bytes:
            d["items"].pop()
            d["items_omitted"] = 1
        if not d["items"]:
            del d["items"]
    return validate(d)


def parse(text: str) -> dict:
    """QR を読んだ文字列から中身を取り出す。"""
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise ReceiptError(f"JSON として読めません: {e}") from None
    return validate(d)


def summarize(receipts: list[dict]) -> dict:
    """受け取った書類（QR の中身）を、税率ごと・登録番号の有無ごとに合計する。

    同じ書類（発行者〔登録番号があればそれ〕・番号・日付・合計・種類が同じ）は1回だけ数える。
    請求書でない書類の ref が、一緒に読んだ請求書（kind に「請求」を含む）の番号と同じなら数えない
    （請求書と同じ取引の入金。二重に仕入れにしない）。
    限界: 前に読んだ請求書との突き合わせ・ref の無い領収書とレシートの重なりは見ない。
    「登録番号あり」は形だけの判定で、公表サイトでの確認・登録日との前後は見ていない（仕入税額控除の可否は別に確かめる）。
    返す値: {"count", "skipped": [理由], "rates": {税率: {"invoice": {total, tax}, "non_invoice": {total, tax}}}, "incl"}
    税込と税抜が混ざっていたら止める（どちらかにそろえて読み直す）。"""
    out = {"count": 0, "skipped": [], "rates": {}, "incl": None}
    seen = set()
    def who(r):
        return r.get("reg") or r["iss"]

    def is_invoice(r):
        return "請求" in str(r.get("kind") or "")

    invoices = {(who(r), r["no"]) for r in receipts if is_invoice(r)}
    acc = defaultdict(lambda: {"invoice": {"total": 0, "tax": 0}, "non_invoice": {"total": 0, "tax": 0}})
    for r in receipts:
        key = (who(r), r["no"], str(r.get("kind") or ""), r["date"], r["total"])
        if key in seen:
            out["skipped"].append(f"{r['iss']} {r['no']}: 同じ書類を2回読みました")
            continue
        seen.add(key)
        if not is_invoice(r) and r.get("ref") and (who(r), r["ref"]) in invoices:
            out["skipped"].append(f"{r['iss']} {r['no']}: 請求書 {r['ref']} の入金の領収書なので数えません")
            continue
        incl = r.get("incl", 1)
        if out["incl"] is None:
            out["incl"] = incl
        elif out["incl"] != incl:
            raise ReceiptError("税込（incl 1）と税抜（incl 0）の書類が混ざっています")
        side = "invoice" if r.get("reg") else "non_invoice"
        for rate, total, tax in r["rates"]:
            acc[rate][side]["total"] += total
            acc[rate][side]["tax"] += tax
        out["count"] += 1
    out["rates"] = {k: acc[k] for k in sorted(acc)}
    return out
