"""消費税の還付申告に関する明細書（法人用）。e-Tax の帳票 SHC015（版 2.0）。

いつ付けるか: 控除不足還付税額のある申告書（一般用）を出すとき（消費税法施行規則22条3項）。
  出典: 国税庁「『消費税の還付申告に関する明細書（法人用）』の記載要領等」Ⅰ 使用目的等
  https://www.nta.go.jp/law/tsutatsu/kobetsu/kansetsu/951225/pdf/youryou_032.pdf
  （Last-Modified 2026-06-30、2026-11-22 取得。SHA256 838bad44…f95f）
  様式 https://www.nta.go.jp/law/tsutatsu/kobetsu/kansetsu/951225/pdf/youshiki_032.pdf （2026-06-30）、
  記載例 https://www.nta.go.jp/taxes/tetsuzuki/shinsei/shinkoku/shohi/07/houjin_kisairei.pdf （2026-08-31）。
  どれも https://www.nta.go.jp/taxes/tetsuzuki/shinsei/shinkoku/shohi/06.htm（申告書・添付書類等）から。
帳票の欄・値の範囲: e-Tax 仕様書 ksk2-2026-08 の「帳票フィールド仕様書(消費-申告)Ver2x.xlsx」SHC015 シートと
  XSD 19XMLスキーマ/shohi/SHC015-002.xsd（e-tax19.CAB）。手続 RSH0020 の 26.0.0・23.2.0 とも SHC015 2.0 を含む
  （手続内帳票対応表（申告）Ver260x・Ver232x、RSH0020-260.xsd・RSH0020-232.xsd）。RSH0040（簡易課税）には含まれない。

記載要領のうちここで行うこと:
- 金額は千円単位（千円未満切捨て）。入力は円で受け、1,000 で割って切り捨てる（Ⅱ1）
- 経理方式は 1 税込・2 税抜（Ⅱ1）。還付申告となった主な理由は 該当 1・非該当 2、その他は内容を書く（Ⅱ3）
- (1) 主な課税資産の譲渡等: 税抜 100万円以上を上位10番目まで。継続的な取引先は合計額で、年月日は書かず「継続」（Ⅱ4(1)）
- (2) 主な輸出取引等の明細: 取引金額の合計額の上位10番目まで（Ⅱ4(2)）
- 3(1) 仕入金額等の明細: (イ－ロ) と小計は帳票フィールド仕様書の【計算】（千円単位の値どうしで計算）。
  ⑩ 課税仕入れ等の税額の合計額は付表2-3 ⑰ と一致する（法36条の適用がある場合を除く。Ⅱ5(1)ヘ）ので、
  入力（purchase_tax_total）がなければ付表2-3 ⑰ の合計の千円未満切捨て
- 3(2) 主な棚卸資産・原材料等の取得: 税抜 100万円以上を上位5番目まで。継続は (1) と同じ（Ⅱ5(2)）
- 3(3) 主な固定資産等の取得: 1件当たり税抜 100万円以上を上位10番目まで（Ⅱ5(3)）
- 取引先の登録番号は 13 桁の数字（帳票フィールド仕様書の書式 9999999999999。「T」は様式に印刷済み）
- 100万円の判定は税抜価額で行う。経理方式が税込のときは、税込みで100万円未満のもの（税抜きでも必ず未満）だけを外し、
  税抜きで100万円以上かは見分けられないので注意を出す

入力（消費税の入力 JSON の refund_statement）:
  accounting: "tax_excluded"（税抜。省略時）か "tax_included"（税込）
  reasons: {exports: true/false, capital_investment: true/false, other: "内容（その他に当たるとき）"}
  sales: [{kind, date, continuous, amount, name, address}]          （(1) 主な課税資産の譲渡等。amount は円）
  exports: [{name, address, amount, goods, customs}]                （(2) 主な輸出取引等の明細）
  export_bank: {bank, bank_kind, branch, branch_kind, type, number}  （輸出取引等に利用する主な金融機関。区分は refund_account と同じ言葉）
  customs_broker: {name, address}                                    （主な通関業者）
  purchases: {goods, sga, non_operating, other}                      （3(1) 損益科目。各 {amount, non_taxable}。円）
  assets: {fixed, deferred, other}                                   （3(1) 資産科目。各 {amount, non_taxable}。円）
  purchase_tax_total                                                 （⑩。省略時は付表2-3 ⑰。円）
  inventory: [{kind, date, continuous, amount, registration_number, name, address}]   （3(2)）
  fixed_assets: [{kind, date, amount, registration_number, name, address}]            （3(3)）
  special_circumstances: "当課税期間中の特殊事情"
"""

from __future__ import annotations

import datetime
import re

from .calculate import ShohiInputError, _date, _yen

FORM_ID = "SHC015"
THRESHOLD = 1_000_000                       # 税抜価額 100万円以上（記載要領 Ⅱ4(1)イ・5(2)イ・5(3)イ）
LIMITS = {"sales": 10, "exports": 10, "inventory": 5, "fixed_assets": 10}   # 上位◯番目まで（同上。XSD の maxOccurs と同じ）
LABELS = {"sales": "主な課税資産の譲渡等", "exports": "主な輸出取引等の明細", "inventory": "主な棚卸資産・原材料等の取得",
          "fixed_assets": "主な固定資産等の取得"}
ACCOUNTING = {"tax_included": "1", "tax_excluded": "2"}
BANK_KINDS = {"銀行": "1", "金庫": "2", "組合": "3", "農協": "4", "漁協": "5"}
BRANCH_KINDS = {"本店": "1", "支店": "2", "本所": "3", "支所": "4", "出張所": "5"}
DEPOSIT_TYPES = {"普通": "1", "当座": "2", "納税準備": "3", "通知": "4", "別段": "5", "貯蓄": "6", "その他": "9"}
PL_ROWS = (("goods", "CID00050", "CID00060", "CID00070"), ("sga", "CID00090", "CID00100", "CID00110"),
           ("non_operating", "CID00130", "CID00140", "CID00150"), ("other", "CID00170", "CID00180", "CID00190"))
PL_TOTAL = ("CID00210", "CID00220", "CID00230")
ASSET_ROWS = (("fixed", "CID00270", "CID00280", "CID00290"), ("deferred", "CID00310", "CID00320", "CID00330"),
              ("other", "CID00350", "CID00360", "CID00370"))
ASSET_TOTAL = ("CID00390", "CID00400", "CID00410")
KEYS = {"accounting", "reasons", "sales", "exports", "export_bank", "customs_broker", "purchases", "assets", "purchase_tax_total",
        "inventory", "fixed_assets", "special_circumstances", "note"}
ROW_KEYS = {"sales": {"kind", "date", "continuous", "amount", "name", "address", "note"},
            "exports": {"name", "address", "amount", "goods", "customs", "note"},
            "inventory": {"kind", "date", "continuous", "amount", "registration_number", "name", "address", "note"},
            "fixed_assets": {"kind", "date", "amount", "registration_number", "name", "address", "note"}}


ERA_FROM = datetime.date(1989, 1, 8)        # 年月日の元号は 4:平成・5:令和（帳票フィールド仕様書）
# 文字の欄の長さ（SHC015-002.xsd の maxLength）
TEXT_LIMITS = {"sales": {"kind": 10}, "exports": {"goods": 40, "customs": 20},
               "inventory": {"kind": 10, "name": 30, "address": 100}, "fixed_assets": {"kind": 10, "name": 30, "address": 100}}


def _check_length(v, limit: int, where: str) -> None:
    if v is not None and len(str(v)) > limit:
        raise ShohiInputError(f"{where}: {limit}文字までです（e-Tax の XSD）: {v}")


def needed(c: dict) -> bool:
    """明細書（法人用）を付ける申告か: 法人の一般課税（申告書（一般用））で控除不足還付税額（第一表⑧）があるとき。
    個人事業者用（SHC025）は未対応（DESIGN §13.7・§13.8）。"""
    return c.get("method", "general") == "general" and c["form_1"]["8"] > 0 and not c["input"].get("individual")


def _thousand(yen: int) -> int:
    return yen // 1000


def _check_keys(x, allowed: set, where: str) -> dict:
    if not isinstance(x, dict):
        raise ShohiInputError(f"{where}: {{…}} の形で書いてください")
    unknown = set(x) - allowed
    if unknown:
        raise ShohiInputError(f"{where}: 知らない項目キーです: {sorted(unknown)}")
    return x


def _registration(v, where: str) -> str | None:
    if v in (None, ""):
        return None
    m = re.fullmatch(r"T?([0-9]{13})", str(v))
    if not m:
        raise ShohiInputError(f"{where}: 登録番号は T と13桁の数字（T は省略可）で書いてください: {v!r}")
    return m.group(1)


def validate(raw: dict | None) -> dict | None:
    """refund_statement の形を確かめ、日付を date にした写しを返す。"""
    if raw is None:
        return None
    s = dict(_check_keys(raw, KEYS, "refund_statement"))
    acc = s.get("accounting", "tax_excluded")
    if acc not in ACCOUNTING:
        raise ShohiInputError(f"refund_statement.accounting は {'・'.join(ACCOUNTING)} のどちらかです: {acc!r}")
    s["accounting"] = acc
    reasons = _check_keys(s.get("reasons") or {}, {"exports", "capital_investment", "other"}, "refund_statement.reasons")
    other = reasons.get("other")
    if other not in (None, "") and not isinstance(other, str):
        raise ShohiInputError("refund_statement.reasons.other: その他に当たるときは還付の理由を文字で書いてください")
    s["reasons"] = {"exports": bool(reasons.get("exports")), "capital_investment": bool(reasons.get("capital_investment")),
                    "other": other or None}
    for name in LIMITS:
        rows = []
        for i, r in enumerate(s.get(name) or [], 1):
            w = f"refund_statement.{name}[{i}]"
            r = dict(_check_keys(r, ROW_KEYS[name], w))
            r["amount"] = _yen(r.get("amount"), w + ".amount")
            if "date" in ROW_KEYS[name]:
                r["date"] = _date(r["date"], w + ".date") if r.get("date") else None
                if r["date"] and r["date"] < ERA_FROM:
                    raise ShohiInputError(f"{w}.date: 元号は平成・令和だけです（帳票フィールド仕様書 4:平成・5:令和）: {r['date']}")
                if r.get("continuous") and r["date"]:
                    raise ShohiInputError(f"{w}: 継続的な取引先のものは年月日を書きません（記載要領 Ⅱ4(1)・5(2)の（注））")
            if "registration_number" in ROW_KEYS[name]:
                r["registration_number"] = _registration(r.get("registration_number"), w + ".registration_number")
            for key, limit in TEXT_LIMITS.get(name, {}).items():
                _check_length(r.get(key), limit, f"{w}.{key}")
            rows.append(r)
        s[name] = rows
    for name, rows in (("purchases", PL_ROWS), ("assets", ASSET_ROWS)):
        src = _check_keys(s.get(name) or {}, {r[0] for r in rows}, f"refund_statement.{name}")
        s[name] = {}
        for key, *_ in rows:
            if key in src:
                v = _check_keys(src[key], {"amount", "non_taxable"}, f"refund_statement.{name}.{key}")
                s[name][key] = {k: _yen(v.get(k), f"refund_statement.{name}.{key}.{k}") for k in ("amount", "non_taxable")}
                if s[name][key]["non_taxable"] > s[name][key]["amount"]:
                    raise ShohiInputError(f"refund_statement.{name}.{key}: non_taxable（課税仕入れにならないもの）が amount を超えています")
    if s.get("purchase_tax_total") is not None:
        s["purchase_tax_total"] = _yen(s["purchase_tax_total"], "refund_statement.purchase_tax_total")
    if s.get("export_bank"):
        b = _check_keys(s["export_bank"], {"bank", "bank_kind", "branch", "branch_kind", "type", "number"},
                        "refund_statement.export_bank")
        for key, table in (("bank_kind", BANK_KINDS), ("branch_kind", BRANCH_KINDS), ("type", DEPOSIT_TYPES)):
            if b.get(key) is not None and b[key] not in table:
                raise ShohiInputError(f"refund_statement.export_bank.{key}: {list(table)} のどれかにしてください: {b[key]!r}")
        # 口座番号: 半角。ゆうちょ銀行は記号・番号を「‐」で区切る（記載要領 Ⅱ4(2)ニ。XSD は14文字まで）
        if b.get("number") is not None and not re.fullmatch(r"[0-9]+(-[0-9]+)?", str(b["number"])):
            raise ShohiInputError("refund_statement.export_bank.number: 口座番号は半角の数字（ゆうちょ銀行は 12345-12345678）で書いてください")
    if s.get("customs_broker"):
        _check_keys(s["customs_broker"], {"name", "address"}, "refund_statement.customs_broker")
    for key, limit in (("bank", 15), ("branch", 15), ("number", 14)):
        _check_length((s.get("export_bank") or {}).get(key), limit, f"refund_statement.export_bank.{key}")
    _check_length(s["reasons"]["other"], 60, "refund_statement.reasons.other")
    _check_length(s.get("special_circumstances"), 200, "refund_statement.special_circumstances")
    return s


def _select(s: dict, name: str, warnings: list[str]) -> list[dict]:
    """記載要領の件数・金額の基準で選び、金額の大きい順に並べる。"""
    rows = sorted(s[name], key=lambda r: -r["amount"])
    if name != "exports":
        small = [r for r in rows if r["amount"] < THRESHOLD]
        if small:
            basis = "税抜" if s["accounting"] == "tax_excluded" else "税込みでも"
            warnings.append(f"還付申告に関する明細書: {LABELS[name]}のうち{basis}100万円未満の {len(small)} 件は書きません"
                            "（記載要領は税抜価額100万円以上のもの）")
            rows = [r for r in rows if r["amount"] >= THRESHOLD]
        if s["accounting"] == "tax_included" and rows:
            warnings.append(f"還付申告に関する明細書: 経理方式が税込なので、{LABELS[name]}が税抜価額で100万円以上かは確かめていません")
    limit = LIMITS[name]
    if len(rows) > limit:
        warnings.append(f"還付申告に関する明細書: {LABELS[name]}は上位{limit}番目までなので、{len(rows) - limit} 件は書きません")
        rows = rows[:limit]
    return rows


def form_values(c: dict) -> tuple[dict, list[str]]:
    """SHC015 の値（タグ → 値。繰り返しはリスト）と注意。課税期間・所在地・名称は IT部の IDREF で入る。"""
    s = c["input"]["refund_statement"]
    warnings: list[str] = []
    kubun = ACCOUNTING[s["accounting"]]
    yn = lambda flag: "1" if flag else "2"  # noqa: E731
    r = s["reasons"]
    v: dict = {"CIB00010": yn(r["exports"]), "CIB00020": yn(r["capital_investment"]), "CIB00040": yn(r["other"])}
    if r["other"]:
        v["CIB00050"] = r["other"]
    if not (r["exports"] or r["capital_investment"] or r["other"]):
        warnings.append("還付申告に関する明細書: 還付申告となった主な理由（reasons）がどれも該当なしです")

    sales = _select(s, "sales", warnings)
    if sales:
        v["CIC00020"] = kubun
        v.update({"CIC00040": [x.get("kind") for x in sales], "CIC00050": [x["date"] for x in sales],
                  "CIC00060": ["継続" if x.get("continuous") else None for x in sales],
                  "CIC00070": [_thousand(x["amount"]) for x in sales],
                  "CIC00080": [x.get("name") for x in sales], "CIC00090": [x.get("address") for x in sales]})
    exports = _select(s, "exports", warnings)
    if exports:
        v.update({"CIC00120": [x.get("name") for x in exports], "CIC00130": [x.get("address") for x in exports],
                  "CIC00140": [_thousand(x["amount"]) for x in exports], "CIC00150": [x.get("goods") for x in exports],
                  "CIC00160": [x.get("customs") for x in exports]})
    b = s.get("export_bank")
    if b:
        v.update({"CIC00190": b.get("bank"), "CIC00200": BANK_KINDS.get(b.get("bank_kind")), "CIC00210": b.get("branch"),
                  "CIC00220": BRANCH_KINDS.get(b.get("branch_kind")), "CIC00230": DEPOSIT_TYPES.get(b.get("type")),
                  "CIC00240": None if b.get("number") is None else str(b["number"])})
    if s.get("customs_broker"):
        v.update({"CIC00260": s["customs_broker"].get("name"), "CIC00270": s["customs_broker"].get("address")})

    # 3(1) 仕入金額等の明細（千円単位の値どうしで【計算】）
    for name, rows, total, kubun_tag in (("purchases", PL_ROWS, PL_TOTAL, "CID00020"), ("assets", ASSET_ROWS, ASSET_TOTAL, "CID00240")):
        if not s[name]:
            continue
        v[kubun_tag] = kubun
        sums = [0, 0, 0]
        for key, a_tag, b_tag, c_tag in rows:
            if key not in s[name]:
                continue
            a, b_ = _thousand(s[name][key]["amount"]), _thousand(s[name][key]["non_taxable"])
            v.update({a_tag: a, b_tag: b_, c_tag: a - b_})
            sums = [sums[0] + a, sums[1] + b_, sums[2] + a - b_]
        v.update(dict(zip(total, sums)))
    if s.get("purchase_tax_total") is not None:
        v["CID00420"] = _thousand(s["purchase_tax_total"])
        if "fuhyo_2_3" in c and s["purchase_tax_total"] != sum(c["fuhyo_2_3"]["17"].values()):
            warnings.append("還付申告に関する明細書: ⑩（purchase_tax_total）が付表2-3 ⑰ と違います"
                            "（記載要領では法36条の適用がある場合を除いて一致します）")
    elif "fuhyo_2_3" in c:
        v["CID00420"] = _thousand(sum(c["fuhyo_2_3"]["17"].values()))      # 付表2-3 ⑰（記載要領 Ⅱ5(1)ヘ）
    if not s["purchases"] and not s["assets"]:
        warnings.append("還付申告に関する明細書: 仕入金額等の明細（purchases・assets）が入力にありません")

    inventory = _select(s, "inventory", warnings)
    if inventory:
        v["CID00440"] = kubun
        v.update({"CID00460": [x.get("kind") for x in inventory], "CID00470": [x["date"] for x in inventory],
                  "CID00480": ["継続" if x.get("continuous") else None for x in inventory],
                  "CID00490": [_thousand(x["amount"]) for x in inventory],
                  "CID00495": [x["registration_number"] for x in inventory],
                  "CID00500": [x.get("name") for x in inventory], "CID00510": [x.get("address") for x in inventory]})
    fixed = _select(s, "fixed_assets", warnings)
    if fixed:
        v["CID00530"] = kubun
        v.update({"CID00550": [x.get("kind") for x in fixed], "CID00560": [x["date"] for x in fixed],
                  "CID00570": [_thousand(x["amount"]) for x in fixed],
                  "CID00575": [x["registration_number"] for x in fixed],
                  "CID00580": [x.get("name") for x in fixed], "CID00590": [x.get("address") for x in fixed]})
    if s.get("special_circumstances"):
        v["CIE00000"] = s["special_circumstances"]
    return v, warnings


def check(c: dict) -> list[str]:
    """計算結果に付ける注意（明細書を付けるべきなのに入力がない など）。"""
    s = c["input"].get("refund_statement")
    if c["input"].get("individual") and c["form_1"]["8"] > 0:
        return ["控除不足還付税額があります。個人事業者用の還付申告に関する明細書（SHC025）は未対応です"
                + ("（refund_statement は使っていません）" if s else "")]
    if needed(c):
        if not s:
            return [f"控除不足還付税額（{c['form_1']['8']:,}円）があるので「消費税の還付申告に関する明細書（法人用）」を添付します"
                    "（消費税法施行規則22条3項）。入力に refund_statement がないため、明細書は作っていません"]
        return form_values(c)[1]
    if s:
        if c.get("method") == "two_tenths" and c["form_1"]["8"] > 0:
            return ["2割特例の還付申告の明細書は未対応です（refund_statement は使っていません）"]
        return ["控除不足還付税額がないので、還付申告に関する明細書（refund_statement）は作っていません"]
    if c.get("method") == "two_tenths" and c["form_1"]["8"] > 0:
        return ["控除不足還付税額があります。2割特例の還付申告の明細書は未対応です"]
    return []
