import json
import os
import time
import gspread
from google.oauth2.service_account import Credentials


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


def get_stock_codes_from_1101() -> list[str]:
    sample_codes = ["1101", "1102", "1103", "2330"]
    valid = [c.strip() for c in sample_codes if c.strip().isdigit() and int(c.strip()) >= 1101]
    return sorted(valid, key=lambda x: int(x))


def fetch_buy_sell_lots(stock_code: str) -> tuple[float, float]:
    # 目前先回傳測試數值，確認寫入試算表成功後再替換成實際買超/賣超抓取
    buy_lots = 0.0
    sell_lots = 0.0
    return buy_lots, sell_lots


def main():
    sheet_id = os.environ["SHEET_ID"]
    ws = get_worksheet(sheet_id, "data")

    codes = get_stock_codes_from_1101()
    rows_to_write = [
        ["股票代號", "合計買超張數", "合計賣超張數", "合計買超減賣超", "狀態"]
    ]

    for code in codes:
        try:
            buy_lots, sell_lots = fetch_buy_sell_lots(code)
            diff_lots = buy_lots - sell_lots
            rows_to_write.append([code, buy_lots, sell_lots, diff_lots, "OK"])
        except Exception as exc:
            rows_to_write.append([code, "", "", "", f"ERR: {exc}"])
        time.sleep(1.0)

    ws.clear()
    ws.update("A1", rows_to_write, value_input_option="USER_ENTERED")
    print(f"已完成寫入，共 {len(rows_to_write) - 1} 檔股票。")


if __name__ == "__main__":
    main()
