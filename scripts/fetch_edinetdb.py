#!/usr/bin/env python3
"""
fetch_edinetdb.py — 財務データ取得スクリプト

データソース:
  Primary  : yfinance（P&L / BS / CF / バリュエーション）
  Secondary: EDINET API（研究開発費・セグメント情報）※ ベストエフォート

出力: data/edinetdb/raw/{ticker}.json
実行: py -X utf8 scripts/fetch_edinetdb.py
"""
import json
import os
import sys
import time
import zipfile
import io
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import numpy as np
import requests
import yfinance as yf
from dotenv import load_dotenv

ROOT = Path(__file__).parent.parent
load_dotenv(ROOT / ".env")

RAW_DIR = ROOT / "data" / "edinetdb" / "raw"
RAW_DIR.mkdir(parents=True, exist_ok=True)

EDINET_BASE = "https://api.edinet-fsa.go.jp/api/v2"
EDINET_KEY = os.getenv("EDINET_SUBSCRIPTION_KEY", "")


# ────────────────────────────────────────────────
# ユーティリティ
# ────────────────────────────────────────────────

def safe_float(val) -> float | None:
    try:
        v = float(val)
        return None if (pd.isna(v) or np.isinf(v)) else v
    except Exception:
        return None


def safe_get_row(df: pd.DataFrame, row_name: str, col: int = 0) -> float | None:
    """DataFrameの行名で値を取得。複数候補を試す"""
    if df is None or df.empty:
        return None
    candidates = [row_name] + [
        k for k in df.index if row_name.lower() in str(k).lower()
    ]
    for c in candidates:
        if c in df.index:
            try:
                series = df.loc[c]
                val = series.iloc[col] if len(series) > col else None
                return safe_float(val)
            except Exception:
                pass
    return None


def jpy_to_oku(val: float | None) -> float | None:
    """円 → 億円"""
    if val is None:
        return None
    return round(val / 1e8, 2)


def growth_rate(current, prior) -> float | None:
    if current is None or prior is None or prior == 0:
        return None
    return round((current - prior) / abs(prior), 4)


# ────────────────────────────────────────────────
# yfinance による財務データ取得
# ────────────────────────────────────────────────

INCOME_ROWS = {
    "revenue":           ["Total Revenue", "Revenue", "Net Sales"],
    "gross_profit":      ["Gross Profit"],
    "operating_income":  ["Operating Income", "Operating Revenue", "EBIT"],
    "net_income":        ["Net Income", "Net Income Common Stockholders"],
    "rnd_expense":       ["Research Development", "Research And Development"],
    "ebitda":            ["EBITDA", "Normalized EBITDA"],
}

BS_ROWS = {
    "total_assets":      ["Total Assets"],
    "equity":            ["Stockholders Equity", "Total Stockholder Equity",
                          "Total Equity Gross Minority Interest"],
    "total_debt":        ["Total Debt", "Long Term Debt And Capital Lease Obligation"],
    "cash":              ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"],
    "current_assets":    ["Current Assets"],
    "current_liab":      ["Current Liabilities"],
    "inventory":         ["Inventory"],
}

CF_ROWS = {
    "operating_cf":      ["Operating Cash Flow", "Total Cash From Operating Activities",
                          "Cash Flows From Operations"],
    "investing_cf":      ["Investing Cash Flow", "Total Cash From Investing Activities"],
    "capex":             ["Capital Expenditure", "Capital Expenditures",
                          "Purchase Of Property Plant Equipment"],
    "free_cf":           ["Free Cash Flow"],
}


def fetch_yfinance(ticker: str) -> dict:
    """yfinance から3期分の財務データを取得"""
    result = {
        "ticker": ticker,
        "fetch_date": date.today().isoformat(),
        "source": "yfinance",
        "errors": [],
        "financials_annual": [],   # 最新3期 [最新, 1年前, 2年前]
        "balance_sheet": {},
        "cashflow_annual": [],
        "market": {},
        "segments": [],
        "edinet": {},
    }

    try:
        t = yf.Ticker(ticker)

        # ── 株価・バリュエーション ──────────────────
        try:
            info = t.info or {}
            result["market"] = {
                "price":       safe_float(info.get("currentPrice") or info.get("regularMarketPrice")),
                "market_cap":  jpy_to_oku(safe_float(info.get("marketCap"))),
                "per":         safe_float(info.get("trailingPE") or info.get("forwardPE")),
                "pbr":         safe_float(info.get("priceToBook")),
                "dividend_yield": safe_float(info.get("dividendYield")),
                "beta":        safe_float(info.get("beta")),
                "52w_high":    safe_float(info.get("fiftyTwoWeekHigh")),
                "52w_low":     safe_float(info.get("fiftyTwoWeekLow")),
                "name":        info.get("longName") or info.get("shortName", ""),
            }
        except Exception as e:
            result["errors"].append(f"market_info: {e}")

        # ── 損益計算書 ──────────────────────────────
        try:
            fin = t.financials   # 列=決算日(降順), 最大4列
            annual = []
            cols = list(fin.columns) if fin is not None and not fin.empty else []
            for i, col in enumerate(cols[:3]):
                row = {"period": str(col)[:10]}
                for key, candidates in INCOME_ROWS.items():
                    for c in candidates:
                        val = safe_float(fin.loc[c, col]) if c in fin.index else None
                        if val is not None:
                            row[key] = jpy_to_oku(val)
                            break
                    else:
                        row[key] = None
                annual.append(row)
            result["financials_annual"] = annual
        except Exception as e:
            result["errors"].append(f"financials: {e}")

        # ── 貸借対照表 ─────────────────────────────
        try:
            bs = t.balance_sheet
            if bs is not None and not bs.empty:
                col = bs.columns[0]   # 最新期
                bs_data = {}
                for key, candidates in BS_ROWS.items():
                    for c in candidates:
                        val = safe_float(bs.loc[c, col]) if c in bs.index else None
                        if val is not None:
                            bs_data[key] = jpy_to_oku(val)
                            break
                    else:
                        bs_data[key] = None
                result["balance_sheet"] = bs_data
        except Exception as e:
            result["errors"].append(f"balance_sheet: {e}")

        # ── キャッシュフロー ────────────────────────
        try:
            cf = t.cashflow
            cf_annual = []
            cols = list(cf.columns) if cf is not None and not cf.empty else []
            for col in cols[:3]:
                row = {"period": str(col)[:10]}
                for key, candidates in CF_ROWS.items():
                    for c in candidates:
                        val = safe_float(cf.loc[c, col]) if c in cf.index else None
                        if val is not None:
                            row[key] = jpy_to_oku(val)
                            break
                    else:
                        row[key] = None
                # FCF = 営業CF + 設備投資（設備投資は負値）
                if row.get("free_cf") is None:
                    opcf = row.get("operating_cf")
                    capex = row.get("capex")
                    if opcf is not None and capex is not None:
                        row["free_cf"] = round(opcf + capex, 2)
                cf_annual.append(row)
            result["cashflow_annual"] = cf_annual
        except Exception as e:
            result["errors"].append(f"cashflow: {e}")

    except Exception as e:
        result["errors"].append(f"yfinance_init: {e}")

    return result


# ────────────────────────────────────────────────
# EDINET による補足データ取得（ベストエフォート）
# ────────────────────────────────────────────────

MAP_FILE = ROOT / "data" / "edinetdb" / "ticker_edinet_map.json"


def load_edinet_map() -> dict:
    if MAP_FILE.exists():
        return json.loads(MAP_FILE.read_text(encoding="utf-8"))
    return {}


def save_edinet_map(m: dict):
    MAP_FILE.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")


def find_edinet_code(company_name: str, search_days: int = 60) -> str | None:
    """EDINET から直近 search_days 日間のリストを検索して EDINET コードを探す"""
    if not EDINET_KEY:
        return None
    for delta in range(0, search_days, 3):
        target = (date.today() - timedelta(days=delta)).isoformat()
        try:
            resp = requests.get(
                f"{EDINET_BASE}/documents.json",
                params={"date": target, "type": 2},
                headers={"Subscription-Key": EDINET_KEY},
                timeout=10,
            )
            if resp.status_code != 200:
                continue
            for doc in resp.json().get("results", []):
                if doc.get("docTypeCode") not in ("120",):
                    continue
                filer = doc.get("filerName", "")
                if company_name in filer or filer in company_name:
                    return doc.get("edinetCode")
        except Exception:
            pass
        time.sleep(0.3)
    return None


def fetch_edinet_xbrl(edinet_code: str) -> dict:
    """EDINET から最新 有価証券報告書 の XBRL を取得し R&D・セグメントを抽出"""
    if not EDINET_KEY or not edinet_code:
        return {}
    # 直近90日でスキャン
    for delta in range(0, 90, 1):
        target = (date.today() - timedelta(days=delta)).isoformat()
        try:
            resp = requests.get(
                f"{EDINET_BASE}/documents.json",
                params={"date": target, "type": 2},
                headers={"Subscription-Key": EDINET_KEY},
                timeout=10,
            )
            if resp.status_code != 200:
                continue
            for doc in resp.json().get("results", []):
                if doc.get("edinetCode") != edinet_code:
                    continue
                if doc.get("docTypeCode") not in ("120",):
                    continue
                if doc.get("xbrlFlag") != "1":
                    continue
                return _parse_xbrl_doc(doc["docID"])
        except Exception:
            pass
        time.sleep(0.2)
    return {}


def _parse_xbrl_doc(doc_id: str) -> dict:
    """XBRL ZIP をダウンロードして主要指標を抽出"""
    try:
        resp = requests.get(
            f"{EDINET_BASE}/documents/{doc_id}",
            params={"type": 5},
            headers={"Subscription-Key": EDINET_KEY},
            timeout=30,
        )
        if resp.status_code != 200:
            return {}
        z = zipfile.ZipFile(io.BytesIO(resp.content))
        xbrl_files = [f for f in z.namelist() if f.endswith(".xbrl")]
        if not xbrl_files:
            return {}
        content = z.read(xbrl_files[0]).decode("utf-8", errors="ignore")
        return _extract_xbrl_metrics(content)
    except Exception:
        return {}


def _extract_xbrl_metrics(content: str) -> dict:
    """XBRLコンテンツから研究開発費・セグメント情報を regex 抽出"""
    result = {}

    # 研究開発費
    for pat in [r"ResearchAndDevelopmentExpenses[^>]*>(\d+)<",
                r"研究開発費[^>]*>(\d+)<"]:
        m = re.search(pat, content)
        if m:
            try:
                result["rnd_xbrl_oku"] = round(int(m.group(1)) / 1e8, 2)
                break
            except Exception:
                pass

    # セグメント情報（簡易）
    segments = []
    for m in re.finditer(
        r"SegmentName[^>]*>([^<]+)<.*?NetSales[^>]*>(\d+)<",
        content, re.DOTALL
    ):
        try:
            segments.append({
                "name": m.group(1).strip(),
                "sales_oku": round(int(m.group(2)) / 1e8, 2),
            })
        except Exception:
            pass
    if segments:
        result["segments"] = segments[:8]

    return result


# ────────────────────────────────────────────────
# メイン
# ────────────────────────────────────────────────

def fetch_all(skip_edinet: bool = False):
    watchlist_path = ROOT / "watchlist.csv"
    df = pd.read_csv(watchlist_path, dtype=str)
    edinet_map = load_edinet_map()
    updated_map = False

    for _, row in df.iterrows():
        ticker = row["ticker"].strip()
        name   = row["name"].strip()
        sector = row.get("sector", "").strip()
        print(f"\n[fetch] {ticker} {name} ...")

        # yfinance データ取得
        data = fetch_yfinance(ticker)
        data["name"] = name
        data["sector"] = sector

        # EDINET 補足（任意）
        if not skip_edinet and EDINET_KEY:
            # EDINET コード解決
            edinet_code = edinet_map.get(ticker)
            if edinet_code is None:
                print(f"  EDINET コード検索中: {name}")
                edinet_code = find_edinet_code(name)
                if edinet_code:
                    edinet_map[ticker] = edinet_code
                    updated_map = True
                    print(f"  → 発見: {edinet_code}")
                else:
                    edinet_map[ticker] = ""  # キャッシュ: 見つからなかった
                    updated_map = True

            if edinet_code:
                print(f"  EDINET XBRL 取得中: {edinet_code}")
                data["edinet"] = fetch_edinet_xbrl(edinet_code)
                if data["edinet"]:
                    print(f"  → セグメント {len(data['edinet'].get('segments',[]))} 件取得")

        # 保存
        out_path = RAW_DIR / f"{ticker.replace('.', '_')}.json"
        out_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        print(f"  → 保存: {out_path.name}")
        time.sleep(1.5)  # yfinance レート制限対策

    if updated_map:
        save_edinet_map(edinet_map)
        print(f"\nEDINET マップ更新: {MAP_FILE}")


if __name__ == "__main__":
    skip = "--no-edinet" in sys.argv
    if skip:
        print("EDINETスキップモードで実行")
    fetch_all(skip_edinet=skip)
    print("\n✓ fetch 完了")
