import json
import os
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from zoneinfo import ZoneInfo

import gspread
import pandas as pd
import requests
from bs4 import BeautifulSoup
from google.oauth2.service_account import Credentials

OUT_FILE = "data/主力淨買超.csv"
SAVE_CSV = False  # 需要同時存本機 CSV 可改為 True

SHEET_TAB = os.environ.get("SHEET_TAB", "data")
MAX_DAYS = 500  # D 欄起最多保留最近 500 個交易日（左新右舊）
FIXED_COLS = ["股票代號", "名稱", "板別"]

URL = "https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco_{code}.djhtm"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://fubon-ebrokerdj.fbs.com.tw/",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
}

INCLUDE_OTC = True
INCLUDE_INNOVATION = True
START_CODE = "1101"
WORKERS = 5
SLEEP_SEC = 0.25
TIMEOUT = 15
CUSTOM_FILE = "stocks.csv"


def get_worksheet(sheet_id: str, tab_name: str = "data"):
    raw_json = os.environ["GCP_SERVICE_ACCOUNT_JSON"]
    info = json.loads(raw_json)
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(info, scopes=scopes)
    client = gspread.authorize(creds)
    return client.open_by_key(sheet_id).worksheet(tab_name)


def parse_int(text: str) -> int | None:
    cleaned = re.sub(r"[,，\s]", "", text or "")
    if not cleaned or not re.fullmatch(r"[+-]?\d+", cleaned):
        return None
    return int(cleaned)


def load_custom_list():
    if not os.path.exists(CUSTOM_FILE):
        return []
    try:
        df = pd.read_csv(CUSTOM_FILE, dtype=str, encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(CUSTOM_FILE, dtype=str, encoding="cp950")
    rows = []
    for _, r in df.iterrows():
        code = str(r.iloc[0]).strip()
        name = str(r.iloc[1]).strip() if df.shape[1] > 1 and pd.notna(r.iloc[1]) else ""
        if re.fullmatch(r"\d{4}", code) and code >= START_CODE:
            rows.append((code, name, "自訂"))
    return rows


def get_openapi_list():
    data = requests.get(
        "https://openapi.twse.com.tw/v1/opendata/t187ap03_L",
        headers=HEADERS,
        timeout=30,
    ).json()
    rows = []
    for d in data:
        code = str(d.get("公司代號", "")).strip()
        name = str(d.get("公司簡稱", "")).strip()
        if re.fullmatch(r"\d{4}", code) and code >= START_CODE:
            rows.append((code, name, "上市"))
    return rows


def get_isin_list(mode: int):
    url = f"https://isin.twse.com.tw/isin/C_public.jsp?strMode={mode}"
    r = requests.get(url, headers=HEADERS, timeout=30)
    soup = BeautifulSoup(r.content.decode("cp950", errors="ignore"), "html.parser")
    rows, markets, section = [], Counter(), ""
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td")
        if not tds:
            continue
        if len(tds) <= 1:
            section = tds[0].get_text(strip=True)
            continue
        if section != "股票":
            continue
        parts = re.split(r"\s+", tds[0].get_text(strip=True), maxsplit=1)
        code = parts[0]
        name = parts[1] if len(parts) > 1 else ""
        market_info = tds[3].get_text(" ", strip=True) if len(tds) > 3 else ""

        if not (re.fullmatch(r"\d{4}", code) and code >= START_CODE):
            continue

        is_innovation = "創新" in market_info
        if is_innovation and not INCLUDE_INNOVATION:
            continue

        board = "創新板" if is_innovation else ("上櫃" if mode == 4 else "上市")
        rows.append((code, name, board))
        if market_info:
            markets[market_info] += 1
    return rows, markets


def get_stock_list():
    merged: dict[str, tuple[str, str]] = {}

    for code, name, board in load_custom_list():
        merged[code] = (name, board)

    modes = [(2, "上市／創新板")] + ([(4, "上櫃")] if INCLUDE_OTC else [])
    for mode, label in modes:
        try:
            rows, markets = get_isin_list(mode)
            print(f"ISIN {label}清單：{len(rows)} 檔 {dict(markets)}", flush=True)
            for code, name, board in rows:
                prev_name, prev_board = merged.get(code, ("", ""))
                merged[code] = (name or prev_name, board or prev_board)
        except Exception as e:
            print(f"ISIN {label}清單取得失敗，略過（{e}）", flush=True)

    try:
        openapi = get_openapi_list()
        print(f"證交所開放資料：{len(openapi)} 檔", flush=True)
        for code, name, board in openapi:
            _, prev_board = merged.get(code, ("", board))
            merged[code] = (name, prev_board or board)
    except Exception as e:
        print(f"證交所開放資料取得失敗，略過（{e}）", flush=True)

    if not merged:
        raise SystemExit("所有股票清單來源都失敗，結束")

    result = [
        (code, info[0], info[1])
        for code, info in sorted(merged.items(), key=lambda x: int(x[0]))
    ]
    board_counts = Counter(b for _, _, b in result)
    print(f"合計 {len(result)} 檔（板別統計：{dict(board_counts)}）", flush=True)
    return result


def extract_date(text: str) -> str | None:
    m = re.search(r"最後更新日[：:]\s*(\d{4}/\d{1,2}/\d{1,2})", text)
    if m:
        y, mo, d = map(int, m.group(1).split("/"))
        return f"{y:04d}/{mo:02d}/{d:02d}"
    return None


def fetch_one(code: str):
    """回傳 (資料日期, 淨買超整數)；抓不到回傳 (None, None)。"""
    for attempt in range(3):
        try:
            r = requests.get(URL.format(code=code), headers=HEADERS, timeout=TIMEOUT)
            r.raise_for_status()
            html = r.content.decode("cp950", errors="ignore")
            soup = BeautifulSoup(html, "html.parser")
            text = soup.get_text(" ", strip=True)
            day = extract_date(text)

            buy_total = None
            sell_total = None

            # 先用整頁文字精準比對「合計買超張數：XXX」與「合計賣超張數：XXX」
            m_buy = re.search(r"合計買超張數[：:\s]*([+-]?[\d,，]+)", text)
            m_sell = re.search(r"合計賣超張數[：:\s]*([+-]?[\d,，]+)", text)
            if m_buy:
                buy_total = parse_int(m_buy.group(1))
            if m_sell:
                sell_total = parse_int(m_sell.group(1))

            # 若表格拆在不同 <td> 導致正則未命中，改逐格對應相鄰儲存格
            if buy_total is None or sell_total is None:
                for tr in soup.find_all("tr"):
                    cells = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
                    for idx, cell in enumerate(cells):
                        if "合計買超張數" in cell and buy_total is None and idx + 1 < len(cells):
                            buy_total = parse_int(cells[idx + 1])
                        if "合計賣超張數" in cell and sell_total is None and idx + 1 < len(cells):
                            sell_total = parse_int(cells[idx + 1])

            if day and buy_total is not None and sell_total is not None:
                net = buy_total - sell_total
                if code in ("1101", "2330"):
                    print(
                        f"[DEBUG] {code} day={day} buy={buy_total} sell={sell_total} net={net}",
                        flush=True,
                    )
                time.sleep(SLEEP_SEC)
                return day, net
            break
        except Exception:
            time.sleep(2 * (attempt + 1))

    time.sleep(SLEEP_SEC)
    return None, None


def build_rolling_rows(
    existing_values: list[list[str]],
    stocks: list[tuple[str, str, str]],
    today_map: dict[str, int],
    target_date: str,
) -> tuple[list[list], int]:
    """
    保留既有 A、B、C（股票代號、名稱、板別）列順序不動；
    若既有表有新未收錄的代號，補在最尾端；
    D 欄起依日期由新到舊（左新右舊）排列，最多保留 MAX_DAYS（500）個交易日。
    """
    stock_info = {code: (name, board) for code, name, board in stocks}

    if existing_values and len(existing_values) >= 2:
        raw_headers = [h.strip() for h in existing_values[0]]
        headers = [h if h else f"col_{i}" for i, h in enumerate(raw_headers)]
        width = len(headers)

        old_rows_map: dict[str, dict[str, str]] = {}
        ordered_codes: list[str] = []

        for r in existing_values[1:]:
            padded = [str(x).strip() for x in r] + [""] * max(0, width - len(r))
            row_dict = dict(zip(headers, padded[:width]))
            code = row_dict.get("股票代號", "").strip()
            if not code:
                continue
            if code not in old_rows_map:
                ordered_codes.append(code)
            old_rows_map[code] = row_dict

        for code, _, _ in stocks:
            if code not in old_rows_map:
                ordered_codes.append(code)
                old_rows_map[code] = {"股票代號": code, "名稱": "", "板別": ""}

        old_date_cols = [
            h for h in raw_headers if h and h not in FIXED_COLS and h != target_date
        ]
        date_cols = sorted(set(old_date_cols + [target_date]), reverse=True)[:MAX_DAYS]

        out_headers = FIXED_COLS + date_cols
        out_rows: list[list] = [out_headers]

        for code in ordered_codes:
            prev = old_rows_map.get(code, {})
            info_name, info_board = stock_info.get(code, ("", ""))
            name = prev.get("名稱", "").strip() or info_name
            board = prev.get("板別", "").strip() or info_board

            row_out: list = [code, name, board]
            for d_col in date_cols:
                if d_col == target_date:
                    row_out.append(today_map[code] if code in today_map else "NO_DATA")
                else:
                    val = prev.get(d_col, "").strip()
                    row_out.append(val if val != "" else "NO_DATA")
            out_rows.append(row_out)

        return out_rows, len(date_cols)

    out_rows = [FIXED_COLS + [target_date]]
    for code, name, board in stocks:
        net_val = today_map[code] if code in today_map else "NO_DATA"
        out_rows.append([code, name, board, net_val])
    return out_rows, 1


def main():
    stocks = get_stock_list()
    total = len(stocks)
    print(f"共 {total} 檔，同時抓 {WORKERS} 檔", flush=True)

    results: dict[str, tuple[str, int]] = {}
    dates = Counter()
    done = 0
    start = time.time()

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(fetch_one, code): code for code, _, _ in stocks}
        for fut in as_completed(futures):
            code = futures[fut]
            d, net = fut.result()
            if d is not None and net is not None:
                dates[d] += 1
                results[code] = (d, net)
            done += 1
            if done % 100 == 0 or done == total:
                print(f"進度 {done}/{total}，已用 {int(time.time() - start)} 秒", flush=True)

    if not results:
        raise SystemExit("沒有抓到任何資料，結束（不寫入）")

    fallback_day = datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y/%m/%d")
    target_date = dates.most_common(1)[0][0] if dates else fallback_day
    today_map = {code: net for code, (_, net) in results.items()}

    sheet_id = os.environ["SHEET_ID"]
    ws = get_worksheet(sheet_id, SHEET_TAB)
    existing_values = ws.get_all_values()

    sheet_rows, kept_days = build_rolling_rows(
        existing_values=existing_values,
        stocks=stocks,
        today_map=today_map,
        target_date=target_date,
    )

    ws.clear()
    ws.update("A1", sheet_rows, value_input_option="USER_ENTERED")
    print(
        f"已寫入 Google Sheet（分頁：{SHEET_TAB}，最新日期：{target_date}），"
        f"共 {len(sheet_rows) - 1} 檔，保留 {kept_days} 個交易日（主日期分佈：{dict(dates)}）。",
        flush=True,
    )

    if SAVE_CSV:
        os.makedirs("data", exist_ok=True)
        df_out = pd.DataFrame(sheet_rows[1:], columns=sheet_rows[0])
        df_out.to_csv(OUT_FILE, index=False, encoding="utf-8-sig")
        print(f"已同步存檔至 {OUT_FILE}", flush=True)


if __name__ == "__main__":
    main()
