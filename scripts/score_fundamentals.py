#!/usr/bin/env python3
"""
score_fundamentals.py — ルールベース・ファンダメンタルズ・スコアリング

スコア構成（合計100点）:
  成長性      25pt  売上成長率・営業益成長率・2年CAGR
  収益性      25pt  営業利益率・ROE・OPM改善
  財務安全性  20pt  自己資本比率・有利子負債・ネットキャッシュ
  CF品質      20pt  営業CF・FCF・CF対売上比率
  セグメント   5pt  セグメント成長状況（EDINETデータ）
  R&D         5pt  研究開発費の水準・成長

判定:
  70+ → 買い候補
  50-69 → 監視継続
  30-49 → 要注意
  < 30  → 除外候補

出力: data/edinetdb/financial_scores.csv
実行: py -X utf8 scripts/score_fundamentals.py
"""
import csv
import json
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent.parent
RAW_DIR = ROOT / "data" / "edinetdb" / "raw"
OUT_CSV = ROOT / "data" / "edinetdb" / "financial_scores.csv"


# ────────────────────────────────────────────────
# データ型
# ────────────────────────────────────────────────

@dataclass
class ScoreResult:
    ticker: str = ""
    name: str = ""
    sector: str = ""
    fetch_date: str = ""

    # スコア
    growth_score: int = 0        # /25
    profit_score: int = 0        # /25
    safety_score: int = 0        # /20
    cf_score: int = 0            # /20
    segment_score: int = 0       # /5
    rnd_score: int = 0           # /5
    total_score: int = 0         # /100
    verdict: str = ""

    # 主要指標（表示用）
    revenue_latest_oku: float | None = None
    revenue_growth_yoy: float | None = None
    revenue_growth_2y: float | None = None
    operating_income_oku: float | None = None
    operating_margin: float | None = None
    operating_margin_prev: float | None = None
    opm_change: float | None = None
    net_income_oku: float | None = None
    roe: float | None = None
    roic: float | None = None
    equity_ratio: float | None = None
    net_debt_oku: float | None = None
    operating_cf_oku: float | None = None
    free_cf_oku: float | None = None
    capex_oku: float | None = None
    rnd_oku: float | None = None
    rnd_ratio: float | None = None
    per: float | None = None
    pbr: float | None = None
    market_cap_oku: float | None = None
    price: float | None = None

    # スコア詳細（文字列リスト）
    growth_detail: str = ""
    profit_detail: str = ""
    safety_detail: str = ""
    cf_detail: str = ""
    segment_detail: str = ""
    rnd_detail: str = ""
    valuation_warning: str = ""


# ────────────────────────────────────────────────
# スコアリング関数
# ────────────────────────────────────────────────

def _pct(v: float | None) -> str:
    return f"{v:.1%}" if v is not None else "N/A"


def _oku(v: float | None) -> str:
    return f"{v:.0f}億" if v is not None else "N/A"


def score_growth(d: dict) -> tuple[int, str, dict]:
    """成長性スコア（0-25pt）"""
    fins = d.get("financials_annual", [])
    metrics = {}
    pts = []
    score = 0

    if len(fins) >= 2:
        rev0 = fins[0].get("revenue")
        rev1 = fins[1].get("revenue")
        op0  = fins[0].get("operating_income")
        op1  = fins[1].get("operating_income")

        # 売上成長率 YoY (0-12pt)
        if rev0 and rev1 and rev1 != 0:
            g = (rev0 - rev1) / abs(rev1)
            metrics["revenue_growth_yoy"] = round(g, 4)
            if g >= 0.15:   s = 12; pts.append(f"売上+{g:.1%}(+12)")
            elif g >= 0.10: s = 9;  pts.append(f"売上+{g:.1%}(+9)")
            elif g >= 0.05: s = 6;  pts.append(f"売上+{g:.1%}(+6)")
            elif g >= 0.0:  s = 2;  pts.append(f"売上+{g:.1%}(+2)")
            else:           s = 0;  pts.append(f"売上{g:.1%}(+0)")
            score += s

        # 営業利益成長率 YoY (0-10pt)
        if op0 and op1 and op1 != 0:
            g = (op0 - op1) / abs(op1)
            metrics["operating_income_growth_yoy"] = round(g, 4)
            if g >= 0.20:   s = 10; pts.append(f"営業益+{g:.1%}(+10)")
            elif g >= 0.10: s = 7;  pts.append(f"営業益+{g:.1%}(+7)")
            elif g >= 0.0:  s = 3;  pts.append(f"営業益+{g:.1%}(+3)")
            else:           s = 0;  pts.append(f"営業益{g:.1%}(+0)")
            score += s

    # 2年売上CAGR (0-3pt)
    if len(fins) >= 3:
        rev0 = fins[0].get("revenue")
        rev2 = fins[2].get("revenue")
        if rev0 and rev2 and rev2 > 0:
            cagr = (rev0 / rev2) ** 0.5 - 1
            metrics["revenue_cagr_2y"] = round(cagr, 4)
            if cagr >= 0.10:
                score += 3; pts.append(f"2年CAGR{cagr:.1%}(+3)")

    return min(score, 25), " | ".join(pts), metrics


def score_profit(d: dict, growth_metrics: dict) -> tuple[int, str, dict]:
    """収益性スコア（0-25pt）"""
    fins = d.get("financials_annual", [])
    bs   = d.get("balance_sheet", {})
    metrics = {}
    pts = []
    score = 0

    if not fins:
        return 0, "データなし", metrics

    f0 = fins[0]
    rev0 = f0.get("revenue")
    op0  = f0.get("operating_income")
    ni0  = f0.get("net_income")

    # 営業利益率 (0-12pt)
    if op0 and rev0 and rev0 > 0:
        opm = op0 / rev0
        metrics["operating_margin"] = round(opm, 4)
        if opm >= 0.20:   s = 12; pts.append(f"OPM{opm:.1%}(+12)")
        elif opm >= 0.15: s = 10; pts.append(f"OPM{opm:.1%}(+10)")
        elif opm >= 0.10: s = 7;  pts.append(f"OPM{opm:.1%}(+7)")
        elif opm >= 0.05: s = 4;  pts.append(f"OPM{opm:.1%}(+4)")
        else:             s = 1;  pts.append(f"OPM{opm:.1%}(+1)")
        score += s

    # OPM 前年比改善 (0-5pt)
    if len(fins) >= 2:
        f1 = fins[1]
        rev1 = f1.get("revenue"); op1 = f1.get("operating_income")
        if op0 and rev0 and op1 and rev1 and rev0 > 0 and rev1 > 0:
            opm0 = op0 / rev0; opm1 = op1 / rev1
            metrics["operating_margin_prev"] = round(opm1, 4)
            delta = opm0 - opm1
            metrics["opm_change"] = round(delta, 4)
            if delta >= 0.02:   score += 5; pts.append(f"OPM改善+{delta:.1%}(+5)")
            elif delta >= 0.0:  score += 2; pts.append(f"OPM横ばい(+2)")
            else:               pts.append(f"OPM悪化{delta:.1%}(+0)")

    # ROE (0-8pt)
    equity = bs.get("equity")
    if ni0 and equity and equity > 0:
        roe = ni0 / equity
        metrics["roe"] = round(roe, 4)
        if roe >= 0.20:   s = 8; pts.append(f"ROE{roe:.1%}(+8)")
        elif roe >= 0.15: s = 6; pts.append(f"ROE{roe:.1%}(+6)")
        elif roe >= 0.10: s = 4; pts.append(f"ROE{roe:.1%}(+4)")
        elif roe >= 0.05: s = 2; pts.append(f"ROE{roe:.1%}(+2)")
        else:             s = 0; pts.append(f"ROE{roe:.1%}(+0)")
        score += s

    return min(score, 25), " | ".join(pts), metrics


def score_safety(d: dict) -> tuple[int, str, dict]:
    """財務安全性スコア（0-20pt）"""
    bs = d.get("balance_sheet", {})
    metrics = {}
    pts = []
    score = 0

    total_assets = bs.get("total_assets")
    equity       = bs.get("equity")
    total_debt   = bs.get("total_debt")
    cash         = bs.get("cash")

    # 自己資本比率 (0-10pt)
    if equity and total_assets and total_assets > 0:
        eq_ratio = equity / total_assets
        metrics["equity_ratio"] = round(eq_ratio, 4)
        if eq_ratio >= 0.60:   s = 10; pts.append(f"自己資本比率{eq_ratio:.1%}(+10)")
        elif eq_ratio >= 0.40: s = 7;  pts.append(f"自己資本比率{eq_ratio:.1%}(+7)")
        elif eq_ratio >= 0.30: s = 4;  pts.append(f"自己資本比率{eq_ratio:.1%}(+4)")
        else:                  s = 1;  pts.append(f"自己資本比率{eq_ratio:.1%}(+1)")
        score += s

    # 有利子負債 / 自己資本 (0-5pt)
    if total_debt and equity and equity > 0:
        de_ratio = total_debt / equity
        if de_ratio < 0.3:    s = 5; pts.append(f"D/E{de_ratio:.2f}(+5)")
        elif de_ratio < 0.8:  s = 3; pts.append(f"D/E{de_ratio:.2f}(+3)")
        elif de_ratio < 1.5:  s = 1; pts.append(f"D/E{de_ratio:.2f}(+1)")
        else:                 s = 0; pts.append(f"D/E{de_ratio:.2f}(+0)")
        score += s

    # ネットキャッシュ = 現金 - 有利子負債 (0-5pt)
    if cash is not None and total_debt is not None:
        net = cash - total_debt
        metrics["net_debt_oku"] = round(net, 2)
        if net > 0:
            score += 5; pts.append(f"ネットキャッシュ{net:.0f}億(+5)")
        else:
            pts.append(f"ネット有利子負債{abs(net):.0f}億(+0)")

    return min(score, 20), " | ".join(pts), metrics


def score_cashflow(d: dict) -> tuple[int, str, dict]:
    """CF品質スコア（0-20pt）"""
    cfs  = d.get("cashflow_annual", [])
    fins = d.get("financials_annual", [])
    metrics = {}
    pts = []
    score = 0

    if not cfs:
        return 0, "CFデータなし", metrics

    cf0 = cfs[0]
    opcf = cf0.get("operating_cf")
    fcf  = cf0.get("free_cf")
    capex = cf0.get("capex")

    # 営業CF > 0 (5pt)
    if opcf is not None:
        metrics["operating_cf_oku"] = opcf
        if opcf > 0:
            score += 5; pts.append(f"営業CF{opcf:.0f}億(+5)")
        else:
            pts.append(f"営業CFマイナス{opcf:.0f}億(+0)")

    # FCF > 0 (5pt)
    if fcf is not None:
        metrics["free_cf_oku"] = fcf
        if fcf > 0:
            score += 5; pts.append(f"FCF{fcf:.0f}億(+5)")
        else:
            pts.append(f"FCFマイナス{abs(fcf):.0f}億(+0)")

    # FCF / 売上高 (0-5pt)
    rev0 = fins[0].get("revenue") if fins else None
    if fcf and rev0 and rev0 > 0:
        fcf_margin = fcf / rev0
        if fcf_margin >= 0.10:   s = 5; pts.append(f"FCF率{fcf_margin:.1%}(+5)")
        elif fcf_margin >= 0.05: s = 3; pts.append(f"FCF率{fcf_margin:.1%}(+3)")
        elif fcf_margin >= 0.0:  s = 1; pts.append(f"FCF率{fcf_margin:.1%}(+1)")
        else:                    s = 0
        score += s

    # 営業CF > 純利益（CF品質担保）(0-5pt)
    ni0 = fins[0].get("net_income") if fins else None
    if opcf and ni0 and ni0 > 0:
        if opcf > ni0:
            score += 5; pts.append(f"CF>純益(+5)")
        elif opcf > ni0 * 0.7:
            score += 2; pts.append(f"CF≒純益(+2)")

    if capex is not None:
        metrics["capex_oku"] = capex

    return min(score, 20), " | ".join(pts), metrics


def score_segment(d: dict) -> tuple[int, str]:
    """セグメント成長スコア（0-5pt）"""
    edinet = d.get("edinet", {})
    segs = edinet.get("segments", [])
    if not segs:
        return 0, "セグメントデータなし（EDINET未取得）"
    count = len(segs)
    if count >= 3:
        return 5, f"{count}セグメント確認(+5)"
    elif count >= 2:
        return 3, f"{count}セグメント確認(+3)"
    else:
        return 1, f"{count}セグメント確認(+1)"


def score_rnd(d: dict) -> tuple[int, str, dict]:
    """研究開発費スコア（0-5pt）"""
    fins = d.get("financials_annual", [])
    edinet = d.get("edinet", {})
    metrics = {}
    pts = []
    score = 0

    # yfinance の R&D
    rnd0 = fins[0].get("rnd_expense") if fins else None
    rnd1 = fins[1].get("rnd_expense") if len(fins) >= 2 else None
    rnd_xbrl = edinet.get("rnd_xbrl_oku")

    rnd = rnd0 or rnd_xbrl
    if rnd:
        metrics["rnd_oku"] = rnd
        rev0 = fins[0].get("revenue") if fins else None
        if rev0 and rev0 > 0:
            ratio = rnd / rev0
            metrics["rnd_ratio"] = round(ratio, 4)
            if ratio >= 0.10:   score += 3; pts.append(f"R&D率{ratio:.1%}(+3)")
            elif ratio >= 0.05: score += 2; pts.append(f"R&D率{ratio:.1%}(+2)")
            elif ratio >= 0.02: score += 1; pts.append(f"R&D率{ratio:.1%}(+1)")

        # 成長判定
        if rnd0 and rnd1 and rnd1 > 0:
            g = (rnd0 - rnd1) / rnd1
            if g >= 0.05: score += 2; pts.append(f"R&D成長+{g:.1%}(+2)")
    else:
        pts.append("R&Dデータなし")

    return min(score, 5), " | ".join(pts), metrics


def valuation_warning(d: dict) -> str:
    """バリュエーション警戒フラグ（スコアには加算しない）"""
    market = d.get("market", {})
    per = market.get("per")
    pbr = market.get("pbr")
    warns = []
    if per and per > 50:   warns.append(f"PER{per:.0f}倍超割高")
    if per and per < 10:   warns.append(f"PER{per:.0f}倍低バリュー")
    if pbr and pbr > 5:    warns.append(f"PBR{pbr:.1f}倍割高")
    if pbr and pbr < 1:    warns.append(f"PBR{pbr:.1f}倍解散価値割れ")
    return " / ".join(warns) if warns else "警戒なし"


def verdict(total: int) -> str:
    if total >= 70: return "買い候補"
    if total >= 50: return "監視継続"
    if total >= 30: return "要注意"
    return "除外候補"


# ────────────────────────────────────────────────
# メイン処理
# ────────────────────────────────────────────────

def score_one(path: Path) -> ScoreResult:
    d = json.loads(path.read_text(encoding="utf-8"))
    r = ScoreResult(
        ticker=d.get("ticker", ""),
        name=d.get("name", ""),
        sector=d.get("sector", ""),
        fetch_date=d.get("fetch_date", ""),
    )

    # 市場データ
    market = d.get("market", {})
    r.per            = market.get("per")
    r.pbr            = market.get("pbr")
    r.market_cap_oku = market.get("market_cap")
    r.price          = market.get("price")

    # 財務データ
    fins = d.get("financials_annual", [])
    if fins:
        r.revenue_latest_oku    = fins[0].get("revenue")
        r.operating_income_oku  = fins[0].get("operating_income")
        r.net_income_oku        = fins[0].get("net_income")
        r.rnd_oku               = fins[0].get("rnd_expense")

    # スコアリング
    gs, gd, gm = score_growth(d)
    ps, pd_, pm = score_profit(d, gm)
    ss, sd, sm  = score_safety(d)
    cs, cd, cm  = score_cashflow(d)
    sgs, sgd    = score_segment(d)
    rs, rd, rm  = score_rnd(d)

    r.growth_score   = gs; r.growth_detail  = gd
    r.profit_score   = ps; r.profit_detail  = pd_
    r.safety_score   = ss; r.safety_detail  = sd
    r.cf_score       = cs; r.cf_detail      = cd
    r.segment_score  = sgs; r.segment_detail = sgd
    r.rnd_score      = rs; r.rnd_detail     = rd
    r.total_score    = gs + ps + ss + cs + sgs + rs
    r.verdict        = verdict(r.total_score)
    r.valuation_warning = valuation_warning(d)

    # 詳細指標
    r.revenue_growth_yoy    = gm.get("revenue_growth_yoy")
    r.revenue_growth_2y     = gm.get("revenue_cagr_2y")
    r.operating_margin      = pm.get("operating_margin")
    r.operating_margin_prev = pm.get("operating_margin_prev")
    r.opm_change            = pm.get("opm_change")
    r.roe                   = pm.get("roe")
    r.equity_ratio          = sm.get("equity_ratio")
    r.net_debt_oku          = sm.get("net_debt_oku")
    r.operating_cf_oku      = cm.get("operating_cf_oku")
    r.free_cf_oku           = cm.get("free_cf_oku")
    r.capex_oku             = cm.get("capex_oku")
    r.rnd_oku               = rm.get("rnd_oku") or r.rnd_oku
    r.rnd_ratio             = rm.get("rnd_ratio")

    return r


def main():
    raw_files = sorted(RAW_DIR.glob("*.json"))
    if not raw_files:
        print(f"データなし: {RAW_DIR}")
        sys.exit(1)

    results = []
    for path in raw_files:
        print(f"スコアリング: {path.stem}")
        try:
            r = score_one(path)
            results.append(r)
        except Exception as e:
            print(f"  エラー: {e}")

    # CSV 出力
    if not results:
        sys.exit(1)

    fieldnames = list(ScoreResult.__dataclass_fields__.keys())
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in results:
            writer.writerow(asdict(r))

    print(f"\n✓ スコア保存: {OUT_CSV}")
    print(f"\n{'銘柄':12} {'スコア':6} {'判定':8} {'OPM':6} {'ROE':6} {'PER':6}")
    print("-" * 55)
    for r in sorted(results, key=lambda x: x.total_score, reverse=True):
        opm = f"{r.operating_margin:.1%}" if r.operating_margin else "N/A"
        roe = f"{r.roe:.1%}" if r.roe else "N/A"
        per = f"{r.per:.1f}" if r.per else "N/A"
        print(f"{r.name[:10]:12} {r.total_score:4}/100  {r.verdict:8} {opm:6} {roe:6} {per:6}")


if __name__ == "__main__":
    main()
