#!/usr/bin/env python3
"""
generate_fundamental_report.py — Markdown レポート生成

出力: reports/fundamental_report.md
実行: py -X utf8 scripts/generate_fundamental_report.py
"""
import csv
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).parent.parent
SCORES_CSV = ROOT / "data" / "edinetdb" / "financial_scores.csv"
REPORT_MD  = ROOT / "reports" / "fundamental_report.md"
REPORT_MD.parent.mkdir(parents=True, exist_ok=True)


def load_scores() -> list[dict]:
    if not SCORES_CSV.exists():
        print(f"スコアCSVが見つかりません: {SCORES_CSV}")
        sys.exit(1)
    with open(SCORES_CSV, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def fmt_pct(v: str, digits: int = 1) -> str:
    try: return f"{float(v)*100:.{digits}f}%"
    except Exception: return "N/A"


def fmt_float(v: str, digits: int = 1) -> str:
    try: return f"{float(v):.{digits}f}"
    except Exception: return "N/A"


def fmt_oku(v: str) -> str:
    try:
        val = float(v)
        if abs(val) >= 10000:
            return f"{val/10000:.2f}兆"
        return f"{val:.0f}億"
    except Exception:
        return "N/A"


VERDICT_EMOJI = {
    "買い候補": "🟢",
    "監視継続": "🟡",
    "要注意":   "🟠",
    "除外候補": "🔴",
}


def build_report(rows: list[dict]) -> str:
    today = date.today().isoformat()
    sorted_rows = sorted(rows, key=lambda x: int(x.get("total_score", 0) or 0), reverse=True)

    lines = [
        f"# ファンダメンタルズ分析レポート",
        f"生成日: {today} | スクリプト: score_fundamentals.py / generate_fundamental_report.py",
        "",
        "> **使い方**: このレポートを `fundamental-quality-checker` に読ませて投資目線の解釈を得てください。",
        "> 数値はすべて自動計算。最終判断は人間が行います。",
        "",
        "---",
        "",
        "## サマリーテーブル",
        "",
        "| 銘柄 | 総合 | 判定 | 成長 | 収益 | 安全 | CF | Seg | R&D | OPM | ROE | PER | PBR |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    for r in sorted_rows:
        emoji = VERDICT_EMOJI.get(r.get("verdict", ""), "")
        lines.append(
            f"| {r['ticker']} {r['name'][:6]} "
            f"| {r['total_score']}/100 "
            f"| {emoji}{r['verdict']} "
            f"| {r['growth_score']}/25 "
            f"| {r['profit_score']}/25 "
            f"| {r['safety_score']}/20 "
            f"| {r['cf_score']}/20 "
            f"| {r['segment_score']}/5 "
            f"| {r['rnd_score']}/5 "
            f"| {fmt_pct(r['operating_margin'])} "
            f"| {fmt_pct(r['roe'])} "
            f"| {fmt_float(r['per'])} "
            f"| {fmt_float(r['pbr'])} |"
        )

    lines += ["", "---", ""]

    # ── 判定カテゴリ別セクション ─────────────────────
    for verdict_label in ["買い候補", "監視継続", "要注意", "除外候補"]:
        category = [r for r in sorted_rows if r.get("verdict") == verdict_label]
        if not category:
            continue
        emoji = VERDICT_EMOJI.get(verdict_label, "")
        lines += [f"## {emoji} {verdict_label} ({len(category)}銘柄)", ""]

        for r in category:
            lines += [
                f"### {r['ticker']} {r['name']}　**{r['total_score']}/100点**",
                "",
                f"**セクター**: {r.get('sector', 'N/A')}　"
                f"**株価**: {fmt_float(r['price'], 0)}円　"
                f"**時価総額**: {fmt_oku(r['market_cap_oku'])}",
                "",
                "#### 主要指標",
                "",
                "| 指標 | 値 | 前年 | 変化 |",
                "|---|---|---|---|",
                f"| 売上高 | {fmt_oku(r['revenue_latest_oku'])} "
                f"| YoY: {fmt_pct(r['revenue_growth_yoy'])} "
                f"| 2年CAGR: {fmt_pct(r['revenue_growth_2y'])} | |",
                f"| 営業利益 | {fmt_oku(r['operating_income_oku'])} | | |",
                f"| 営業利益率 | {fmt_pct(r['operating_margin'])} "
                f"| {fmt_pct(r['operating_margin_prev'])} "
                f"| {fmt_pct(r['opm_change'])} |",
                f"| 純利益 | {fmt_oku(r['net_income_oku'])} | | |",
                f"| ROE | {fmt_pct(r['roe'])} | | |",
                f"| 自己資本比率 | {fmt_pct(r['equity_ratio'])} | | |",
                f"| ネット有利子負債 | {fmt_oku(r['net_debt_oku'])} | | |",
                f"| 営業CF | {fmt_oku(r['operating_cf_oku'])} | | |",
                f"| FCF | {fmt_oku(r['free_cf_oku'])} | | |",
                f"| 設備投資 | {fmt_oku(r['capex_oku'])} | | |",
                f"| 研究開発費 | {fmt_oku(r['rnd_oku'])} ({fmt_pct(r['rnd_ratio'])}) | | |",
                f"| PER | {fmt_float(r['per'])}倍 | | |",
                f"| PBR | {fmt_float(r['pbr'])}倍 | | |",
                "",
                "#### スコア詳細",
                "",
                f"- **成長性 {r['growth_score']}/25**: {r['growth_detail'] or '—'}",
                f"- **収益性 {r['profit_score']}/25**: {r['profit_detail'] or '—'}",
                f"- **安全性 {r['safety_score']}/20**: {r['safety_detail'] or '—'}",
                f"- **CF    {r['cf_score']}/20**: {r['cf_detail'] or '—'}",
                f"- **セグメント {r['segment_score']}/5**: {r['segment_detail'] or '—'}",
                f"- **R&D   {r['rnd_score']}/5**: {r['rnd_detail'] or '—'}",
                "",
                f"⚠️ **バリュエーション警戒**: {r['valuation_warning']}",
                "",
                "---",
                "",
            ]

    # ── フッター ─────────────────────────────────────
    lines += [
        "## 注記",
        "",
        "- データソース: yfinance（主要財務），EDINET API（研究開発費・セグメント情報）",
        "- 財務数値は yfinance の最新年次データ（3期分）。単位は億円。",
        "- スコアリング基準は `scripts/score_fundamentals.py` を参照。",
        "- **Claude APIは使用していません。数値はすべてルールベースで計算しています。**",
        "- 投資判断の最終責任は人間にあります。",
        "",
        f"*自動生成: {today} — `py -X utf8 scripts/generate_fundamental_report.py`*",
    ]

    return "\n".join(lines)


def main():
    rows = load_scores()
    report = build_report(rows)
    REPORT_MD.write_text(report, encoding="utf-8")
    print(f"✓ レポート生成: {REPORT_MD}")
    print(f"  {len(rows)} 銘柄分析完了")


if __name__ == "__main__":
    main()
