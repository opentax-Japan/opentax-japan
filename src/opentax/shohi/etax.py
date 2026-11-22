"""消費税の計算結果を、e-Tax 仕様セット ksk2-2026-08 の手続の帳票に割り当てる。

一般課税: 手続 RSH0020（消費税及び地方消費税申告（一般・法人））。SHA010（申告書（一般用）第一表・第二表）・SHB017（付表1-3）・SHB033（付表2-3）。
  控除不足還付税額があり入力に refund_statement があれば SHC015（消費税の還付申告に関する明細書（法人用）。refund_statement.py）も。
簡易課税: 手続 RSH0040（消費税及び地方消費税申告（簡易課税・法人））。SHA020（申告書（簡易課税用）第一表・第二表）・SHB047（付表4-3）・SHB067（付表5-3）。
個人事業者（入力に taxpayer）: 手続 RSH0010（一般・個人）・RSH0030（簡易課税・個人）。帳票は法人と同じ様式（第一表は SHA010-010・
SHA020-009、付表1-3・2-3・4-3・5-3・6）。e-Tax 仕様書「手続一覧（申告）」Ver260x・Ver232x と「手続内帳票対応表（申告）」Ver260x・Ver232x
（ksk2-2026-08、2026-11-22 確認）。令和8年分は 26.0.0、令和7年分以前は 23.2.0。令和9年分以後の版と3割特例の帳票は仕様書にないので止める。
金額が 0 の欄は出さない（空欄）。帳票の【計算】の式の欄も、計算した値をそのまま入れる。
"""

from __future__ import annotations

import datetime
import re
import unicodedata

from ..etax.xsd_layout import load_layout
from ..etax.xtx import NO_IDREF, XtxError, build_document, build_form, build_it, tax_office_codes
from ..red.etax_ksk2_2026_08 import SOFT_NAME, refund_account_values
from . import refund_statement

SPEC_SET = "ksk2-2026-08"
MY_NUMBER_RE = "[0-9]{12}"
PROCEDURE_ID = "RSH0020"
PROCEDURE_NAME = "消費税及び地方消費税申告(一般・法人)"   # 手続XSD の注記
PROCEDURE_VR = "26.0.0"
FORMS = ("SHA010", "SHB017", "SHB033")
SIMPLIFIED_NAME = "消費税及び地方消費税申告(簡易課税・法人)"
# 令和8年10月1日以後に開始する課税期間は令和8年度版（26.0.0。第一表が新様式）、それより前は令和5年度版（23.2.0）。
# e-Tax 仕様書「手続一覧（申告）」Ver260x・Ver232x、「手続内帳票対応表（申告）」Ver260x・Ver232x。付表6（2割特例）は 23.2.0 にだけある
NEW_VERSION_FROM = datetime.date(2026, 10, 1)
# (方法, 令和8年度版か) → 手続ID・manifest の手続の key・手続名・版・帳票（帳票ID, layout の名前）
PROCEDURES = {
    ("general", True): (PROCEDURE_ID, "RSH0020", PROCEDURE_NAME, PROCEDURE_VR,
                        (("SHA010", "SHA010"), ("SHB017", "SHB017"), ("SHB033", "SHB033"))),
    ("general", False): (PROCEDURE_ID, "RSH0020-232", PROCEDURE_NAME, "23.2.0",
                         (("SHA010", "SHA010-10"), ("SHB017", "SHB017"), ("SHB033", "SHB033"))),
    ("simplified", True): ("RSH0040", "RSH0040", SIMPLIFIED_NAME, "26.0.0",
                           (("SHA020", "SHA020"), ("SHB047", "SHB047"), ("SHB067", "SHB067"))),
    ("simplified", False): ("RSH0040", "RSH0040-232", SIMPLIFIED_NAME, "23.2.0",
                            (("SHA020", "SHA020-9"), ("SHB047", "SHB047"), ("SHB067", "SHB067"))),
    ("two_tenths", False): (PROCEDURE_ID, "RSH0020-232", PROCEDURE_NAME, "23.2.0", (("SHA010", "SHA010-10"), ("SHB070", "SHB070"))),
}
# 個人事業者。手続内帳票対応表（申告）Ver260x・Ver232x では RSH0010・RSH0030 の帳票の版はどちらの版の手続でも同じ
# （SHA010 10.0・SHA020 9.0・SHB017 2.0・SHB033 2.0・SHB047 1.0・SHB067 1.0・SHB070 1.0）。国税庁「令和8年分 消費税及び地方消費税の
# 確定申告の手引き 個人事業者用」（一般用・簡易課税用）の記載例の様式ID も NTA1SHA010010100・NTA1SHA020010090
INDIVIDUAL_NAMES = {"RSH0010": "消費税及び地方消費税申告(一般・個人)", "RSH0030": "消費税及び地方消費税申告(簡易課税・個人)"}
INDIVIDUAL_FORMS = {"general": ("RSH0010", (("SHA010", "SHA010-10"), ("SHB017", "SHB017"), ("SHB033", "SHB033"))),
                    "simplified": ("RSH0030", (("SHA020", "SHA020-9"), ("SHB047", "SHB047"), ("SHB067", "SHB067"))),
                    "two_tenths": ("RSH0010", (("SHA010", "SHA010-10"), ("SHB070", "SHB070")))}
INDIVIDUAL_VERSIONS = {2026: ("", "26.0.0")}                     # 年分 → (manifest の key の後ろ, 版)。それより前は 23.2.0
INDIVIDUAL_LAST_YEAR = 2026                                      # 令和9年分以後の版は e-Tax 仕様書（ksk2-2026-08）にない
INDIVIDUAL_FIRST_YEAR = 2023                                     # 23.2.0（令和5年度）より前の版・旧税率の付表は作らない


def is_new_version(c: dict) -> bool:
    start = c["input"]["period"]["start"]
    start = start if isinstance(start, datetime.date) else datetime.date.fromisoformat(str(start))
    return start >= NEW_VERSION_FROM


def procedure(c: dict) -> dict:
    """その課税期間・方法の手続（id・key・name・vr・forms＝[(帳票ID, layout の名前)]）。"""
    method = c.get("method", "general")
    if method == "three_tenths":
        raise XtxError("3割特例の e-Tax の様式（付表）は e-Tax 仕様書（ksk2-2026-08）にまだありません（e-Tax仕様未公表）。"
                       ".xtx は作れません（計算結果だけです）")
    if c["input"].get("individual"):
        year = c["input"]["period"]["start"]
        year = (year if isinstance(year, datetime.date) else datetime.date.fromisoformat(str(year))).year
        if year < INDIVIDUAL_FIRST_YEAR:
            raise XtxError(f"{year}年分の個人事業者の消費税の申告の .xtx は作れません（令和5年分以後だけ）")
        if year > INDIVIDUAL_LAST_YEAR:
            raise XtxError(f"{year}年分の個人事業者の消費税の申告の e-Tax の版は、e-Tax 仕様書（ksk2-2026-08）にまだありません（未公表）")
        pid, forms = INDIVIDUAL_FORMS[method]
        suffix, vr = INDIVIDUAL_VERSIONS.get(year, ("-232", "23.2.0"))
        return {"id": pid, "key": pid + suffix, "name": INDIVIDUAL_NAMES[pid], "vr": vr, "forms": forms}
    key = (method, is_new_version(c))
    if key not in PROCEDURES:
        raise XtxError("2割特例は令和8年9月30日以前に開始する課税期間だけです")
    pid, pkey, name, vr, forms = PROCEDURES[key]
    return {"id": pid, "key": pkey, "name": name, "vr": vr, "forms": forms}
NAMESPACE = "http://xml.e-tax.nta.go.jp/XSD/shohi"
SHINKOKU_KAKUTEI = "1"   # 申告の種類 1:確定（帳票フィールド仕様書（消費-申告）SHA010 の値の範囲）


def _ab(v: dict) -> tuple[int, int, int]:
    return v["reduced"], v["standard"], v["reduced"] + v["standard"]


# 個人事業者の申告書の氏名・屋号の欄（SHA010-010・SHA020-009 の XSD の IDREF の選択肢）。屋号がなければ「名称又は屋号」は空欄
_NAME_TAGS = {"SHA010": (("AAI00060", "AAI00070", "AAI00100", "AAI00110"), ("AAN00040", "AAN00050", "AAN00070", "AAN00080")),
              "SHA020": (("ABH00060", "ABH00070", "ABH00100", "ABH00110"), ("ABM00040", "ABM00050", "ABM00070", "ABM00080"))}


def _individual_names(tp: dict, form_id: str) -> dict:
    out = {}
    for yago_kn, yago, nm_kn, nm in _NAME_TAGS[form_id]:
        out.update({yago_kn: "NOZEISHA_YAGO_KN" if tp.get("trade_name") and tp.get("trade_name_kana") else NO_IDREF,
                    yago: "NOZEISHA_YAGO" if tp.get("trade_name") else NO_IDREF,
                    nm_kn: "NOZEISHA_NM_KN" if tp.get("name_kana") else NO_IDREF, nm: "NOZEISHA_NM"})
    return out


def form_values(c: dict) -> dict[str, dict]:
    values = _form_values(c)
    if c["input"].get("individual"):
        first = "SHA020" if c.get("method") == "simplified" else "SHA010"
        values[first].update(_individual_names(c["input"]["taxpayer"], first))
    return values


def _form_values(c: dict) -> dict[str, dict]:
    if c.get("method") == "three_tenths":
        raise XtxError("3割特例の様式（付表）は未公表です（e-Tax仕様未公表）")
    if c.get("method") == "simplified":
        return _simplified_values(c)
    if c.get("method") == "two_tenths":
        return _two_tenths_values(c)
    t1, t2, f1, f2 = c["fuhyo_1_3"], c["fuhyo_2_3"], c["form_1"], c["form_2"]
    v17: dict = {}
    for tags, val in ((("DSB00010", "DSB00020", "DSB00030"), t1["1"]), (("DSC00020", "DSC00030", "DSC00040"), t1["1-1"]),
                      (("DSD00010", "DSD00020", "DSD00030"), t1["2"]), (("DSF00020", "DSF00030", "DSF00040"), t1["4"]),
                      (("DSF00060", "DSF00070", "DSF00080"), t1["5"]), (("DSF00110", "DSF00120", "DSF00130"), t1["5-1"]),
                      (("DSF00180", "DSF00190", "DSF00200"), t1["6"]), (("DSF00220", "DSF00230", "DSF00240"), t1["7"])):
        v17.update(zip(tags, _ab(val)))
    v17.update({"DSC00060": t1["1-2"], "DSC00070": t1["1-2"], "DSF00150": t1["5-2"], "DSF00160": t1["5-2"]})
    v17.update({"DSG00000": t1["8"], "DSH00000": t1["9"], "DSI00010": t1["10"], "DSI00020": t1["11"],
                "DSJ00010": t1["12"], "DSJ00020": t1["13"]})

    v33: dict = {}
    for tags, val in ((("DTB00020", "DTB00030", "DTB00040"), t2["1"]), (("DTE00020", "DTE00030", "DTE00040"), t2["9"]),
                      (("DTE00060", "DTE00070", "DTE00080"), t2["10"]), (("DTE00280", "DTE00290", "DTE00300"), t2["11"]),
                      (("DTE00320", "DTE00330", "DTE00340"), t2["12"]), (("DTE00240", "DTE00250", "DTE00260"), t2["17"]),
                      (("DTF00010", "DTF00020", "DTF00030"), t2["18"]), (("DTI00020", "DTI00030", "DTI00040"), t2["26"])):
        v33.update(zip(tags, _ab(val)))
    for line, tags in (("19", ("DTG00030", "DTG00040", "DTG00050")), ("20", ("DTG00070", "DTG00080", "DTG00090")),
                       ("21", ("DTG00110", "DTG00120", "DTG00130")), ("22", ("DTG00150", "DTG00160", "DTG00170")),
                       ("16", ("DTE00200", "DTE00210", "DTE00220"))):
        if line in t2:
            v33.update(zip(tags, _ab(t2[line])))
    v33.update({"DTE00100": t2["13"], "DTE00110": t2["13"], "DTE00130": t2["14"], "DTE00140": t2["14"]})
    v33.update({"DTB00050": t2["2"], "DTB00060": t2["3"], "DTB00070": t2["4"], "DTC00010": t2["5"], "DTC00020": t2["6"],
                "DTC00030": t2["7"], "DTD00000": t2["8"]})

    vA: dict = {"AAJ00010": f1["1"], "AAJ00020": f1["2"], "AAJ00030": f1["3"], "AAJ00050": f1["4"], "AAJ00060": f1["5"],
                "AAJ00070": f1["6"], "AAJ00080": f1["7"], "AAJ00090": f1["8"], "AAJ00100": f1["9"], "AAJ00110": f1["10"],
                "AAJ00120": f1["11"], "AAJ00130": f1["12"], "AAJ00180": f1["15"], "AAJ00190": f1["16"],
                "AAK00020": f1["17"], "AAK00030": f1["18"], "AAK00050": f1["19"], "AAK00060": f1["20"], "AAK00070": f1["21"],
                "AAK00080": f1["22"], "AAK00090": f1["23"], "AAK00130": f1["26"],
                # 第二表
                "AAP00000": f2["1"], "AAQ00040": f2["5"], "AAQ00050": f2["6"], "AAQ00060": f2["7"], "AAS00000": f2["11"],
                "AAT00040": f2["15"], "AAT00050": f2["16"], "AAU00000": f2["17"], "AAV00010": f2["18"],
                "AAW00010": f2["20"], "AAW00040": f2["23"],
                "AAR00020": f2["9"], "AAR00030": f2["10"], "AAV00020": f2["19"]}
    out = {"SHA010": vA, "SHB017": v17, "SHB033": v33}
    if c["input"].get("refund_statement") and refund_statement.needed(c):
        out[refund_statement.FORM_ID] = refund_statement.form_values(c)[0]   # 還付申告に関する明細書（法人用）
    return out


def _two_tenths_values(c: dict) -> dict[str, dict]:
    t6, f1, f2 = c["fuhyo_6"], c["form_1"], c["form_2"]
    v70: dict = {}
    for tags, val in ((("AYB00020", "AYB00030", "AYB00040"), t6["1"]), (("AYB00060", "AYB00070", "AYB00080"), t6["2"]),
                      (("AYB00100", "AYB00110", "AYB00120"), t6["3"]), (("AYB00140", "AYB00150", "AYB00160"), t6["4"]),
                      (("AYB00180", "AYB00190", "AYB00200"), t6["5"]), (("AYB00220", "AYB00230", "AYB00240"), t6["6"]),
                      (("AYC00020", "AYC00030", "AYC00040"), t6["7"]), (("AYD00020", "AYD00030", "AYD00040"), t6["8"])):
        v70.update(zip(tags, _ab(val)))
    vA = {"AAJ00010": f1["1"], "AAJ00020": f1["2"], "AAJ00030": f1["3"], "AAJ00050": f1["4"], "AAJ00060": f1["5"],
          "AAJ00070": f1["6"], "AAJ00080": f1["7"], "AAJ00090": f1["8"], "AAJ00100": f1["9"], "AAJ00110": f1["10"],
          "AAJ00120": f1["11"], "AAJ00130": f1["12"], "AAJ00180": f1["15"], "AAJ00190": f1["16"],
          "AAK00020": f1["17"], "AAK00030": f1["18"], "AAK00050": f1["19"], "AAK00060": f1["20"], "AAK00070": f1["21"],
          "AAK00080": f1["22"], "AAK00090": f1["23"], "AAK00130": f1["26"],
          "AAP00000": f2["1"], "AAQ00040": f2["5"], "AAQ00050": f2["6"], "AAQ00060": f2["7"], "AAS00000": f2["11"],
          "AAT00040": f2["15"], "AAT00050": f2["16"], "AAU00000": f2["17"], "AAV00010": f2["18"],
          "AAW00010": f2["20"], "AAW00040": f2["23"]}
    return {"SHA010": vA, "SHB070": v70}


def _simplified_values(c: dict) -> dict[str, dict]:
    t4, t5, f1, f2 = c["fuhyo_4_3"], c["fuhyo_5_3"], c["form_1"], c["form_2"]
    v47: dict = {}
    for tags, val in ((("DUB00010", "DUB00020", "DUB00030"), t4["1"]), (("DUC00010", "DUC00020", "DUC00030"), t4["1-1"]),
                      (("DUD00010", "DUD00020", "DUD00030"), t4["2"]), (("DUE00010", "DUE00020", "DUE00030"), t4["3"]),
                      (("DUF00020", "DUF00030", "DUF00040"), t4["4"]), (("DUF00060", "DUF00070", "DUF00080"), t4["5"]),
                      (("DUF00100", "DUF00110", "DUF00120"), t4["6"]), (("DUF00140", "DUF00150", "DUF00160"), t4["7"])):
        v47.update(zip(tags, _ab(val)))
    v47.update({"DUG00000": t4["8"], "DUH00000": t4["9"], "DUI00010": t4["10"], "DUI00020": t4["11"],
                "DUJ00010": t4["12"], "DUJ00020": t4["13"]})

    v67: dict = {}
    for tags, val in ((("DVB00020", "DVB00030", "DVB00040"), t5["1"]), (("DVB00060", "DVB00070", "DVB00080"), t5["2"]),
                      (("DVB00100", "DVB00110", "DVB00120"), t5["3"]), (("DVB00140", "DVB00150", "DVB00160"), t5["4"]),
                      (("DVE00730", "DVE00740", "DVE00750"), t5["37"])):
        v67.update(zip(tags, _ab(val)))
    if t5["single"]:
        v67["DVC00010"] = t5["single"]                                             # 区分 1:90％〜6:40％ は事業区分の番号と同じ
        v67.update(zip(("DVC00020", "DVC00030", "DVC00040"), _ab(t5["5"])))
    else:
        v67.update(zip(("DVD00030", "DVD00040", "DVD00050"), _ab(t5["6"])))
        for t, v in t5["by_type"].items():
            n = int(t) - 1
            a = 70 + 60 * n                                                        # ⑦〜⑫ DVD00070・00130・…
            v67.update({f"DVD{a:05d}": v["net"]["reduced"], f"DVD{a + 10:05d}": v["net"]["standard"],
                        f"DVD{a + 30:05d}": v["net_total"], f"DVD{a + 40:05d}": v["ratio"]})
            b = 480 + 40 * n                                                       # ⑭〜⑲ DVD00480・00520・…
            v67.update(zip((f"DVD{b:05d}", f"DVD{b + 10:05d}", f"DVD{b + 20:05d}"), _ab(v["tax"])))
        v67.update(zip(("DVD00440", "DVD00450", "DVD00460"), _ab(t5["13"])))
        v67.update(zip(("DVE00020", "DVE00030", "DVE00040"), _ab(t5["20"])))
        if "21" in t5:
            v67["DVE00070"] = t5["21"]["type"]
            v67.update(zip(("DVE00080", "DVE00090", "DVE00100"), _ab(t5["21"])))
        for n, val in t5["pairs"].items():
            a = 130 + 40 * (int(n) - 22)                                           # ㉒〜㊱ DVE00130・00170・…
            v67.update(zip((f"DVE{a:05d}", f"DVE{a + 10:05d}", f"DVE{a + 20:05d}"), _ab(val)))

    vA: dict = {"ABI00010": f1["1"], "ABI00020": f1["2"], "ABI00030": f1["3"], "ABI00050": f1["4"], "ABI00060": f1["5"],
                "ABI00070": f1["6"], "ABI00080": f1["7"], "ABI00090": f1["8"], "ABI00100": f1["9"], "ABI00110": f1["10"],
                "ABI00120": f1["11"], "ABI00130": f1["12"], "ABI00170": f1["15"], "ABI00180": f1["16"],
                "ABJ00020": f1["17"], "ABJ00030": f1["18"], "ABJ00050": f1["19"], "ABJ00060": f1["20"], "ABJ00070": f1["21"],
                "ABJ00080": f1["22"], "ABJ00090": f1["23"], "ABJ00130": f1["26"],
                # 第二表
                "ABO00000": f2["1"], "ABP00040": f2["5"], "ABP00050": f2["6"], "ABP00060": f2["7"], "ABR00000": f2["11"],
                "ABS00040": f2["15"], "ABS00050": f2["16"], "ABT00000": f2["17"], "ABU00010": f2["18"],
                "ABV00010": f2["20"], "ABV00040": f2["23"]}
    for t, v in f1["reference"].items():                                           # 参考事項 第1種〜第6種
        a = 40 + 30 * (int(t) - 1)
        vA.update({f"ABL{a:05d}": v["thousand"], f"ABL{a + 10:05d}": v["ratio"]})
    return {"SHA020": vA, "SHB047": v47, "SHB067": v67}


# 個人事業者だけの欄: 公金受取口座の利用（1 希望する・2 希望しない）。帳票フィールド仕様書（消費-申告）SHA010 Ver10x の AAI00250・
# SHA020 Ver9x の ABH00250（手続 RSH0020・RSH0040 は入力不可）。国税庁「令和8年分 消費税及び地方消費税の確定申告の手引き
# 個人事業者用（一般用）」34ページ E。入力の filing.public_refund_account が true なら 1
_PUBLIC_ACCOUNT_TAG = {"SHA010": "AAI00250", "SHA020": "ABH00250"}


def text_values(c: dict) -> dict:
    v = _text_values(c)
    if c["input"].get("individual"):
        tag = _PUBLIC_ACCOUNT_TAG["SHA020" if c.get("method") == "simplified" else "SHA010"]
        v[tag] = "1" if (c["input"].get("filing") or {}).get("public_refund_account") else "2"
    return v


def _text_values(c: dict) -> dict:
    if c.get("method") == "simplified":
        return _simplified_text(c)
    d = c["input"]
    filing = d.get("filing") or {}
    kb = lambda flag: "1" if flag else "2"  # noqa: E731
    # 控除税額の計算方法: 1 個別対応方式・2 一括比例配分方式・3 全額控除・8 2割特例（令和5年度版の第一表）
    way = "8" if c.get("method") == "two_tenths" else {"individual": "1", "lump_sum": "2"}.get(c.get("deduction"), "3")
    v = {"AAL00010": "2", "AAL00020": "2", "AAL00030": "2", "AAL00040": "2",     # 付記事項: 割賦・延払・工事進行・現金主義 なし
         "AAM00020": way,
         "AAO00010": "2", "AAO00020": "2",                                        # 改正法附則による税額の特例計算 なし
         "AAI00230": kb(filing.get("tax_accountant_article30")), "AAI00240": kb(filing.get("tax_accountant_article33_2")),
         "AAY00000": kb(filing.get("notify_refund"))}
    if is_new_version(c):
        # 令和8年度版の第一表: 参考事項「売上税額の積上げ計算の適用」。
        # 令和5年度版の同じ欄は「課税標準額に対する消費税額の計算の特例の適用」で、使わない（一般用の書き方 21ページ）
        v["AAM00010"] = kb(c.get("sales_accumulation"))
    if d["base_period_sales"]:
        v["AAM00030"] = d["base_period_sales"] // 1000                           # 基準期間の課税売上高（千円）
    return v


def _simplified_text(c: dict) -> dict:
    filing = c["input"].get("filing") or {}
    kb = lambda flag: "1" if flag else "2"  # noqa: E731
    return {"ABK00010": "2", "ABK00020": "2", "ABK00030": "2", "ABK00040": "2",   # 付記事項: 割賦・延払・工事進行・現金主義 なし
            "ABL00210": kb(c["form_1"]["special"]),                               # 特例計算適用（令57③）
            "ABN00010": "2", "ABN00020": "2",                                     # 改正法附則による税額の特例計算 なし
            "ABH00230": kb(filing.get("tax_accountant_article30")), "ABH00240": kb(filing.get("tax_accountant_article33_2")),
            "ABX00000": kb(filing.get("notify_refund")),
            **({"ABL00010": "2"} if is_new_version(c) else {})}                   # 令和8年度版: 売上税額の積上げ計算 なし


def it_values(c: dict, zeimusho_xsd: bytes) -> dict:
    d = c["input"]
    who = "taxpayer" if d.get("individual") else "company"
    co, period = d[who], d["period"]
    if not re.fullmatch(r"\d{16}", co.get("user_id") or ""):
        raise XtxError(f"{who}.user_id: e-Tax の利用者識別番号（16桁の数字）を入れてください")
    code = co.get("tax_office_code")
    if not code:
        codes = tax_office_codes(zeimusho_xsd).get(unicodedata.normalize("NFKC", co.get("tax_office") or ""), [])
        if len(codes) != 1:
            raise XtxError(f"{who}.tax_office: 税務署「{co.get('tax_office')}」のコードを1つに決められません（{codes}）")
        code = codes[0]
    v: dict = {"zeimusho_CD": code, "zeimusho_NM": co["tax_office"], "NOZEISHA_ID": co["user_id"],
               "NOZEISHA_NM": co["name"], "NOZEISHA_ADR": co["address"], "procedure_CD": procedure(c)["id"],
               "procedure_NM": procedure(c)["name"], "KAZEI_KIKAN_FROM": period["start"], "KAZEI_KIKAN_TO": period["end"],
               "SHINKOKU_KBN": SHINKOKU_KAKUTEI}
    if d.get("individual"):
        # 個人番号は入力にあるときだけ出す（所得税の kojin/etax.py と同じ。見本・テストには書かない）
        optional = {"NOZEISHA_NM_KN": co.get("name_kana"), "NOZEISHA_YAGO": co.get("trade_name"),
                    "NOZEISHA_YAGO_KN": co.get("trade_name_kana") if co.get("trade_name") else None}
        if co.get("my_number"):
            if not re.fullmatch(MY_NUMBER_RE, co["my_number"]):
                raise XtxError("taxpayer.my_number: 個人番号は12桁の数字です")
            optional["kojinbango"] = co["my_number"]
    else:
        optional = {"NOZEISHA_NM_KN": co.get("name_kana"), "DAIHYO_NM": co.get("representative"),
                    "DAIHYO_NM_KN": co.get("representative_kana"), "hojinbango": co.get("corporate_number")}
    v.update({k: x for k, x in optional.items() if x})
    if (d.get("filing") or {}).get("submitted_on"):
        v["TEISYUTSU_DAY"] = datetime.date.fromisoformat(str(d["filing"]["submitted_on"]))
    if co.get("zip"):
        m = re.fullmatch(r"(\d{3})-?(\d{4})", co["zip"])
        if not m:
            raise XtxError(f"{who}.zip: 郵便番号は 123-4567 の形で入れてください: {co['zip']}")
        v.update({"zip1": m.group(1), "zip2": m.group(2)})
    if co.get("phone"):
        m = re.fullmatch(r"(\d{2,6})-(\d{1,4})-(\d{3,4})", co["phone"])
        if not m:
            raise XtxError(f"{who}.phone: 電話番号は 086-000-0000 の形で入れてください: {co['phone']}")
        v.update({"tel1": m.group(1), "tel2": m.group(2), "tel3": m.group(3)})
    if d.get("refund_account"):
        v.update(refund_account_values(d["refund_account"]))
    return v


def build_xtx(c: dict, zeimusho_xsd: bytes, today: datetime.date, tenpu: dict | None = None) -> bytes:
    proc = procedure(c)
    values = form_values(c)
    # 還付申告に関する明細書は手続 RSH0020 の帳票の最後（RSH0020-260.xsd・RSH0020-232.xsd の並び）
    forms_of = tuple(proc["forms"]) + (((refund_statement.FORM_ID, refund_statement.FORM_ID),) if refund_statement.FORM_ID in values else ())
    values[forms_of[0][0]].update(text_values(c))
    it, it_ids = build_it(load_layout(SPEC_SET, f"IT-{proc['key']}"), it_values(c, zeimusho_xsd), {})
    who = "taxpayer" if c["input"].get("individual") else "company"
    preparer = (c["input"].get("filing") or {}).get("preparer") or c["input"][who]["name"]
    forms = []
    for form_id, layout in forms_of:
        vals = {k: x for k, x in values[form_id].items() if x not in (None, 0, "0.00", "0.0")}
        attrs = {"id": f"{form_id}-1", "page": "1", "softNM": SOFT_NAME, "sakuseiNM": preparer, "sakuseiDay": today.isoformat()}
        forms.append(build_form(load_layout(SPEC_SET, layout), vals, it_ids, attrs))
    from ..red.etax_ksk2_2026_08 import tenpu_forms
    return build_document(proc["id"], proc["vr"], it, forms, NAMESPACE, tenpu_forms(tenpu, it_ids, preparer, today))
