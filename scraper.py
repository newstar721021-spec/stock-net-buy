import json
import os
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import gspread
import requests
from bs4 import BeautifulSoup
from google.oauth2.service_account import Credentials

BASE_URL = "https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco_{code}.djhtm"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://fubon-ebrokerdj.fbs.com.tw/",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}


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


def parse_number(text: str) -> float | None:
    cleaned = re.sub(r"[,，\s]", "", text or "")
    if not cleaned or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", cleaned):
        return None
    return float(cleaned)


def format_num(val: float) -> int | float:
    return int(val) if float(val).is_integer() else round(val, 2)


def extract_date_str(soup: BeautifulSoup) -> str:
    m_upd = re.search(r"最後更新日[:：]?\s*(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", soup.get_text(" ", strip=True))
    if m_upd:
        return f"{int(m_upd.group(1)):04d}/{int(m_upd.group(2)):02d}/{int(m_upd.group(3)):02d}"

    full_text = soup.get_text(" ", strip=True)
    m = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", full_text)
