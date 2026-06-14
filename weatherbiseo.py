import streamlit as st
import json
import os
import re
import folium
from streamlit_folium import st_folium

from datetime import datetime
from bs4 import BeautifulSoup

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, WebDriverException

st.set_page_config(
    page_title="외출비서",
    page_icon="🌤️",
    layout="wide"
)

weekday_kr = ["월", "화", "수", "목", "금", "토", "일"]
today = datetime.now()
today_text = f"{today.year}. {today.month}. {today.day}. <{weekday_kr[today.weekday()]}> {today.hour:02d}:{today.minute:02d}"

DEFAULT_WEATHER = {
    "location": "기본값",
    "weather_text": "정보없음",
    "weather_code": "DB00",
    "temperature": 0,
    "feels_like": 0,
    "rain_prob": 0,
    "rain_amount_mm": 0,
    "humidity": 0,
    "wind_speed_mps": 0,
    "pm25": 0,
    "pm10": 0,
    "temp_min": 0,
    "temp_max": 0,
}

DEFAULT_INDEX = {
    "location": "기본값",
    "uv_index": "낮음",
    "oak_pollen": "낮음",
    "pine_pollen": "낮음",
    "uv_today_table": [],
    "mosquito_index": 0,
}

def _to_float(value, default=0):
    if value is None:
        return default

    match = re.search(r"-?\d+\.?\d*", str(value))
    return float(match.group()) if match else default

def _to_int(value, default=0):
    """'24°C', '60%', '1 mm' 같은 문자열에서 숫자만 안전하게 추출."""
    if value is None:
        return default
    digits = "".join(ch for ch in str(value) if ch.isdigit() or ch == "-")
    return int(digits) if digits not in ["", "-"] else default

from selenium.webdriver.chrome.service import Service

from selenium.webdriver.chrome.service import Service

def make_chrome_driver(headless=True):
    options = Options()

    options.binary_location = "/usr/bin/chromium"

    # 중요
    options.page_load_strategy = "eager"

    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1400,1000")

    service = Service("/usr/bin/chromedriver")

    driver = webdriver.Chrome(
        service=service,
        options=options
    )

    # 중요
    driver.set_page_load_timeout(120)

    return driver

def find_first(driver, selectors, timeout=8):
    """여러 CSS selector 후보 중 먼저 잡히는 요소를 반환."""
    wait = WebDriverWait(driver, timeout)
    last_error = None
    for selector in selectors:
        try:
            return wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, selector)))
        except TimeoutException as e:
            last_error = e
    raise last_error or TimeoutException("No selector matched")


def search_weather_page(driver, address):
    try:
        driver.get("https://www.weather.go.kr/w/index.do")
    except Exception as e:
        raise RuntimeError("기상청 메인 페이지 로딩 실패") from e

    pop_search = WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "a[data-role='pop-local-search']"))
    )
    driver.execute_script("arguments[0].click();", pop_search)

    search_box = WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "#index-local-search input[title='주요지명으로 입력']"))
    )
    driver.execute_script(
        """
        const input = arguments[0];
        const value = arguments[1];
        input.focus();
        input.value = '';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.value = value;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
        """,
        search_box,
        address
    )

    send_search = WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "#index-local-search a[data-role='search']"))
    )
    driver.execute_script("arguments[0].click();", send_search)

    result = WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "a[data-role='place']"))
    )
    driver.execute_script("arguments[0].click();", result)

    WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "#cur-aws-table"))
    )


def parse_weather_page(driver, address):
    soup = BeautifulSoup(driver.page_source, "html.parser")
    today_slide = soup.select_one(".dfs-daily-slide-box.active")

    weather_icon_el = None

    if today_slide:

        if today.hour < 12:
            weather_icon_el = today_slide.select_one(".daily-weather-am .wic")

            if weather_icon_el is None:
                weather_icon_el = today_slide.select_one(".daily-weather-pm .wic")

        else:
            weather_icon_el = today_slide.select_one(".daily-weather-pm .wic")

            if weather_icon_el is None:
                weather_icon_el = today_slide.select_one(".daily-weather-am .wic")

    if weather_icon_el is None:
        weather_icon_el = soup.select_one(".wic")

    weather_text = (
        weather_icon_el.get_text(" ", strip=True)
        if weather_icon_el
        else "정보없음"
    )

    weather_code = (
        next(
            (
                cls
                for cls in weather_icon_el.get("class", [])
                if re.match(r"^[DN]B\d+$", cls)
            ),
            "UNKNOWN"
        )
        if weather_icon_el
        else "UNKNOWN"
    )

    aws_table = soup.select_one("#cur-aws-table")
    if not aws_table:
        raise RuntimeError("AWS 실황 테이블을 찾지 못했습니다.")

    aws_cells = aws_table.select("tbody tr td")
    if len(aws_cells) < 4:
        raise RuntimeError("AWS 실황 테이블 칸 개수가 부족합니다.")

    temp_cell = aws_cells[0].get_text(" ", strip=True)
    wind_speed_text = aws_cells[1].get_text(" ", strip=True)
    humidity_text = aws_cells[2].get_text(" ", strip=True)
    rain_amount_text = aws_cells[3].get_text(" ", strip=True)

    temp_match = re.search(r"(\d+\.?\d*)", temp_cell)
    feel_match = re.search(r"\((\d+\.?\d*)", temp_cell)

    temperature_text = temp_match.group(1) if temp_match else "24"
    feels_like_text = feel_match.group(1) if feel_match else temperature_text

    pm25_el = soup.select_one(".cmp-cur-weather-air li:nth-of-type(1) .air-lvv")
    pm10_el = soup.select_one(".cmp-cur-weather-air li:nth-of-type(2) .air-lvv")
    pm25_text = pm25_el.get_text(strip=True) if pm25_el else "0"
    pm10_text = pm10_el.get_text(strip=True) if pm10_el else "50"

    if rain_amount_text.strip() == "-":
        rain_amount_text = "0"

    today_slide = soup.select_one(".dfs-daily-slide .dfs-daily-slide-box.active")
    if today_slide:
        minmax_spans = today_slide.select(".daily-minmax span")
        temp_min_text = minmax_spans[0].get_text(strip=True) if len(minmax_spans) > 0 else "0"
        temp_max_text = minmax_spans[1].get_text(strip=True) if len(minmax_spans) > 1 else "0"

        rain_am_el = today_slide.select_one(".daily-pop-am span")
        rain_pm_el = today_slide.select_one(".daily-pop-pm span")
        rain_am_text = rain_am_el.get_text(strip=True) if rain_am_el else "-"
        rain_pm_text = rain_pm_el.get_text(strip=True) if rain_pm_el else "-"
        rain_prob_text = rain_pm_text if rain_am_text.strip() == "-" else rain_am_text
    else:
        temp_min_text = "0"
        temp_max_text = "0"
        rain_prob_text = "0"

    return {
        "location": address,
        "weather_text": weather_text,
        "weather_code": weather_code,
        "temperature": _to_float(temperature_text),
        "feels_like": _to_float(feels_like_text, _to_float(temperature_text)),
        "wind_speed_mps": _to_float(wind_speed_text, 0),
        "rain_prob": _to_int(rain_prob_text, 0),
        "rain_amount_mm": _to_float(rain_amount_text, 0),
        "humidity": _to_int(humidity_text),
        "pm25": _to_int(pm25_text),
        "pm10": _to_int(pm10_text),
        "temp_min": _to_float(temp_min_text),
        "temp_max": _to_float(temp_max_text),
        "rain_prob_am": _to_int(rain_am_text, 0),
        "rain_prob_pm": _to_int(rain_pm_text, 0),
    }


def search_index_page(driver, address):
    driver.get("https://www.weather.go.kr/w/forecast/life/composite-index.do")

    pop_search = WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "a[data-role='pop-local-search']"))
    )
    driver.execute_script("arguments[0].click();", pop_search)

    search_box = WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "#pop-local-search input[title='주요지명으로 입력']"))
    )
    driver.execute_script(
        """
        const input = arguments[0];
        const value = arguments[1];
        input.focus();
        input.value = '';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.value = value;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
        """,
        search_box,
        address
    )

    driver.execute_script(
        """
        const input = arguments[0];

        input.focus();

        ['keydown', 'keypress', 'keyup'].forEach(type => {
            input.dispatchEvent(new KeyboardEvent(type, {
                key: 'Enter',
                code: 'Enter',
                keyCode: 13,
                which: 13,
                bubbles: true,
                cancelable: true
            }));
        });
        """,
        search_box
    )
    result = WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "#pop-local-search li.place a[data-role='place']"))
    )
    driver.execute_script("arguments[0].click();", result)

    WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "#chart2_li_list"))
    )
    WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "table.uv_tbl"))
    )


def parse_index_page(driver, address):
    soup = BeautifulSoup(driver.page_source, "html.parser")

    uv_el = soup.select_one("#chart2_li_list li:nth-of-type(1) .info_alert")
    oak_el = soup.select_one("#chart2_li_list li:nth-of-type(2) .info_alert")
    pine_el = soup.select_one("#chart2_li_list li:nth-of-type(3) .info_alert")

    uv_text = uv_el.get_text(strip=True) if uv_el else "낮음"
    oak_pollen_text = oak_el.get_text(strip=True) if oak_el else "중간"
    pine_pollen_text = pine_el.get_text(strip=True) if pine_el else "중간"

    uv_today_table = []
    uv_table = soup.select_one("table.uv_tbl")
    if uv_table:
        time_headers = uv_table.select("thead tr:nth-of-type(2) th")[:4]
        uv_cells = uv_table.select("tbody tr td")[:4]

        for th, td in zip(time_headers, uv_cells):
            time_text = th.get_text("~", strip=True)
            level_text = td.get_text(" ", strip=True)
            if not level_text or level_text == "-":
                level_text = "-"
            uv_today_table.append({
                "시간대": time_text,
                "자외선지수": level_text,
            })

    return {
        "location": address,
        "uv_index": uv_text,
        "oak_pollen": oak_pollen_text,
        "pine_pollen": pine_pollen_text,
        "uv_today_table": uv_today_table,
    }

def search_mosquito_page(driver):
    driver.get("https://data.seoul.go.kr/dataList/OA-13285/S/1/datasetView.do")
    WebDriverWait(driver, 15).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "#AXGridTarget_AX_bodyText_AX_0_AX_3_AX_0"))
    )


def parse_mosquito_page(driver):
    soup = BeautifulSoup(driver.page_source, "html.parser")
    mosquito_el = soup.select_one("#AXGridTarget_AX_bodyText_AX_0_AX_3_AX_0")
    mosquito_text = mosquito_el.get_text(strip=True) if mosquito_el else "40"
    return _to_float(mosquito_text, 40)


def GetAllWeatherInfo(address, headless=True):
    driver = None
    try:
        driver = make_chrome_driver(headless=headless)
        search_weather_page(driver, address)
        weather_result = parse_weather_page(driver, address)
        search_index_page(driver, address)
        index_result = parse_index_page(driver, address)

        search_mosquito_page(driver)
        index_result["mosquito_index"] = parse_mosquito_page(driver)

        return weather_result, index_result
    finally:
        if driver and headless:
            driver.quit()


if "weather_data" not in st.session_state:
    st.session_state.weather_data = DEFAULT_WEATHER.copy()

if "index_data" not in st.session_state:
    st.session_state.index_data = DEFAULT_INDEX.copy()

weather_data = st.session_state.weather_data
index_data = st.session_state.index_data

weather_text = weather_data.get("weather_text")
weather_code = weather_data.get("weather_code")
temperature = weather_data["temperature"]
feels_like = weather_data["feels_like"]
rain_prob = weather_data.get("rain_prob", 0)
rain_amount_mm = weather_data["rain_amount_mm"]
humidity = weather_data["humidity"]
wind_speed = weather_data.get("wind_speed_mps", 0)
pm25 = weather_data.get("pm25", 0)
pm10 = weather_data.get("pm10", 0)
temp_min = weather_data.get("temp_min", 0)
temp_max = weather_data.get("temp_max", 0)

uv_index = index_data.get("uv_index", "낮음")
oak_pollen = index_data.get("oak_pollen", "낮음")
pine_pollen = index_data.get("pine_pollen", "낮음")
mosquito_index = index_data.get("mosquito_index", 0)

def get_prepare_items_for_conditions(weather, index, user_settings, place_label, address):
    item_details = {}

    def add_item(item, reason):
        if item not in item_details:
            item_details[item] = []
        item_details[item].append(reason)

    place = f"{place_label} - {address}"
    weather_text = weather.get("weather_text", "")
    weather_code = weather.get("weather_code", "")
    rain_period = "오전" if today.hour < 12 else "오후"
    rain_amount = weather.get("rain_amount_mm", 0)
    rain_am = weather.get("rain_prob_am", 0)
    rain_pm = weather.get("rain_prob_pm", 0)
    wind = weather.get("wind_speed_mps", 0)
    now_temp = weather.get("temperature", 0)
    max_temp = weather.get("temp_max", now_temp)
    pm25_value = weather.get("pm25", 0)
    pm10_value = weather.get("pm10", 0)

    oak = index.get("oak_pollen", "낮음")
    pine = index.get("pine_pollen", "낮음")
    mosquito_value = index.get("mosquito_index", 0)
    uv_table = index.get("uv_today_table", [])

    pollen_levels = ["낮음", "중간", "높음", "매우 높음"]

    if user_settings.get("pollen", False):
        if pollen_levels.index(oak) >= pollen_levels.index("중간") or pollen_levels.index(pine) >= pollen_levels.index("중간"):
            add_item("알러지약", f"{place} / 꽃가루: 참나무 {oak}, 소나무 {pine}")

    mosquito_thresholds = {"상": 25, "중": 50, "하": 70}
    mosquito_threshold = mosquito_thresholds.get(user_settings.get("mosquito_sensitivity", "중"), 50)
    if mosquito_value >= mosquito_threshold:
        add_item("모기기피제", f"{place} / 모기지수 {mosquito_value}")

    dust_thresholds = {"상": (26, 71), "중": (36, 81), "하": (46, 91)}
    pm25_threshold, pm10_threshold = dust_thresholds.get(user_settings.get("dust_sensitivity", "중"), (36, 81))
    if pm25_value >= pm25_threshold or pm10_value >= pm10_threshold:
        add_item("마스크", f"{place} / PM2.5 {pm25_value}µg/m³, PM10 {pm10_value}µg/m³")

    uv_bad_times = [
        row.get("시간대", "")
        for row in uv_table
        if row.get("자외선지수") in ["매우높음", "위험"]
    ]

    if max_temp >= 25 and uv_bad_times:
        time_text = ", ".join(uv_bad_times)
        add_item("선크림", f"{place} / {time_text}")
        add_item("양산", f"{place} / {time_text}")

    rain_times = []
    if rain_am >= 60:
        rain_times.append("오전")
    if rain_pm >= 60:
        rain_times.append("오후")

    if rain_times:
        rain_time_text = "/".join(rain_times)
        if wind >= 7 or rain_amount >= 10:
            add_item("장우산", f"{place} / {rain_time_text}, 강수량 {rain_amount}mm, 바람 {wind}m/s")
        else:
            add_item("단우산", f"{place} / {rain_time_text}")

    rain_weather_keywords = ["비", "소나기", "빗방울", "천둥", "뇌우"]
    rain_weather_codes = {
        "DB05", "DB06", "DB07",
        "NB07", "NB08", "NB14", "NB15", "NB20"
    }

    is_raining_weather = (
        any(keyword in weather_text for keyword in rain_weather_keywords)
        or weather_code in rain_weather_codes
    )

    if is_raining_weather and not rain_times:
        add_item("단우산", f"{place} / {rain_period}, 현재 날씨 {weather_text}")

    if now_temp <= 8 or (now_temp <= 12 and wind >= 6):
        add_item("목도리", f"{place} / 기온 {now_temp}°C, 바람 {wind}m/s")

    if now_temp <= 3 or (now_temp <= 7 and wind >= 6):
        add_item("장갑", f"{place} / 기온 {now_temp}°C, 바람 {wind}m/s")

    if now_temp <= 5 or (now_temp <= 8 and wind >= 5):
        add_item("귀마개", f"{place} / 기온 {now_temp}°C, 바람 {wind}m/s")

    return item_details

def calculate_outdoor_difficulty(records, prepared_items):
    if not records:
        return None

    item_count = len([item for item in prepared_items if item != "특별히 없음"])
    score = 1.2 + min(item_count * 0.85, 4.5)

    max_heat = 0
    max_cold = 0
    max_rain = 0
    max_air = 0
    max_wind = 0
    max_uv = 0
    max_mosquito = 0

    for record in records.values():
        w = record.get("weather", {})
        i = record.get("index", {})
        temp = w.get("temperature", 0)
        temp_max_value = w.get("temp_max", temp)
        rain_amount_value = w.get("rain_amount_mm", 0)
        rain_prob_value = w.get("rain_prob", 0)
        wind_value = w.get("wind_speed_mps", 0)
        pm25_value = w.get("pm25", 0)
        pm10_value = w.get("pm10", 0)
        mosquito_value = i.get("mosquito_index", 0)
        uv_levels = [row.get("자외선지수", "") for row in i.get("uv_today_table", [])]

        max_heat = max(max_heat, max(0, (temp_max_value - 28) * 0.35))
        max_cold = max(max_cold, max(0, (5 - temp) * 0.35))
        max_rain = max(max_rain, (rain_prob_value / 100) * min(2.2, rain_amount_value / 8 + wind_value / 12))
        max_air = max(max_air, min(1.6, max(pm25_value / 55, pm10_value / 95)))
        max_wind = max(max_wind, min(1.2, wind_value / 8))
        max_mosquito = max(max_mosquito, min(1.0, mosquito_value / 80))
        if any(level == "위험" for level in uv_levels):
            max_uv = max(max_uv, 1.5)

        elif any(level == "매우높음" for level in uv_levels):
            max_uv = max(max_uv, 1.0)

        elif any(level == "높음" for level in uv_levels):
            max_uv = max(max_uv, 0.5)

    score += min(max_heat, 2.0)
    score += min(max_cold, 2.0)
    score += max_rain + max_air + max_wind + max_uv + max_mosquito
    return min(10, max(1, round(score, 1)))


if "persistent_items" not in st.session_state:
    st.session_state.persistent_items = []
if "loaded_route_keys" not in st.session_state:
    st.session_state.loaded_route_keys = []
if "route_weather_records" not in st.session_state:
    st.session_state.route_weather_records = {}
if "persistent_item_details" not in st.session_state:
    st.session_state.persistent_item_details = {}

items_to_prepare = st.session_state.persistent_items.copy()
if not items_to_prepare:
    items_to_prepare = ["특별히 없음"]

def get_data_file(username):
    safe_name = username.strip().replace(" ", "_")
    return f"user_data_{safe_name}.json"


def load_data(username):
    file = get_data_file(username)
    if os.path.exists(file):
        with open(file, "r", encoding="utf-8") as f:
            return json.load(f)

    return {
        "home": "",
        "school": "",
        "work": "",
        "etc": "",
        "tops": [],
        "bottoms": [],
        "outerwear": [],
        "items": [],
        "pollen": False,
        "dust": False,
        "mosquito": False,
        "heat": False,
        "cold": False,
        "dust_sensitivity": "중",
        "mosquito_sensitivity": "중",
    }


def save_data(username, data):
    file = get_data_file(username)
    with open(file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


st.markdown("""
<style>

.weather-hero {
    display: flex;
    align-items: center;
    gap: 22px;
    margin-bottom: 10px;
}

.weather-icon-big {
    font-size: 82px;
    line-height: 1;
}

.metric-big {
    font-size: 88px;
    font-weight: 950;
    line-height: 0.95;
    margin: 0;
    color: #0f172a;
}

.weather-sub {
    font-size: 22px;
    font-weight: 800;
    color: #475569;
    margin-top: 8px;
    margin-bottom: 18px;
}

.uv-title-small {
    font-size: 18px;
    font-weight: 850;
    margin-top: 10px;
    margin-bottom: 4px;
    color: #334155;
}


.index-high {
    color: #d94848;
    font-weight: bold;
}

.index-mid {
    color: #d9822b;
    font-weight: bold;
}

.index-low {
    color: #2f9e44;
    font-weight: bold;
}

.empty-route {
    color: #777;
    font-style: italic;
}

.date-big {
    font-size: 42px;
    font-weight: 950;
    color: #1f2937;
    margin-bottom: 28px;
    padding: 22px 28px;
    border-radius: 24px;
    background: linear-gradient(135deg, #e0f2fe, #f8fafc);
    border: 2px solid #dbeafe;
    box-shadow: 0 8px 24px rgba(15, 23, 42, 0.08);
}

.settings-title {
    font-size: 34px;
    font-weight: 950;
    margin-bottom: 10px;
}

.settings-help {
    font-size: 22px;
    font-weight: 700;
    color: #475569;
    margin-bottom: 24px;
}

.big-select label, .big-check label {
    font-size: 24px !important;
    font-weight: 850 !important;
}

.big-select div[data-baseweb="select"] {
    font-size: 22px;
    min-height: 58px;
}

.big-check [data-testid="stCheckbox"] p {
    font-size: 22px;
    font-weight: 800;
}

.big-save button {
    font-size: 24px !important;
    font-weight: 900 !important;
    padding: 14px 28px !important;
}

.difficulty-wrapper {
    margin-top: 10px;
    margin-bottom: 12px;
}

.difficulty-title {
    font-size: 42px;
    font-weight: 900;
    margin-bottom: 12px;
}

.difficulty-bar {
    position: relative;
    width: 100%;
    height: 70px;
    border-radius: 999px;
    background: linear-gradient(90deg, #2ecc71, #f1c40f, #e74c3c);
    border: 2px solid #ddd;
}

.difficulty-marker {
    position: absolute;
    top: -8px;
    width: 18px;
    height: 86px;
    background: white;
    border: 4px solid #222;
    border-radius: 5px;
    transform: translateX(-50%);
}

.difficulty-scale {
    display: flex;
    justify-content: space-between;
    font-size: 22px;
    font-weight: 700;
    color: #555;
    margin-top: 10px;
}

.difficulty-score {
    font-size: 36px;
    font-weight: 900;
    margin-top: 16px;
}

.difficulty-message {
    font-size: 34px;
    font-weight: 900;
    padding: 22px;
    border-radius: 20px;
    margin-top: 18px;
}

.prepare-title {
    font-size: 38px;
    font-weight: 900;
    margin-bottom: 14px;
}

.prepare-item {
    display: inline-block;
    background-color: #f1f5f9;
    border-radius: 999px;
    padding: 16px 24px;
    margin: 8px;
    font-size: 28px;
    font-weight: 800;
}

.prepare-final-message {
    font-size: 34px;
    font-weight: 900;
    margin-top: 20px;
}
</style>
""", unsafe_allow_html=True)


st.sidebar.title("🌈 외출비서1.0")

username = st.sidebar.text_input("사용자 이름")
if not username.strip():
    st.sidebar.warning("사용자 이름을 입력하세요.")
    st.stop()

data = load_data(username)

route_keys_to_load = [key for key in ["home", "school", "work", "etc"] if data.get(key)]
all_routes_loaded = bool(route_keys_to_load) and set(route_keys_to_load).issubset(set(st.session_state.loaded_route_keys))

outdoor_difficulty = calculate_outdoor_difficulty(st.session_state.route_weather_records, items_to_prepare) if all_routes_loaded else None


data.setdefault("pollen", False)
data.setdefault("dust_sensitivity", "중")
data.setdefault("mosquito_sensitivity", "중")

page = st.sidebar.radio(
    "메뉴",
    ["Home", "Today's Location", "Closet", "Personal Settings"]
)

st.sidebar.caption(f"현재 사용자: {username}")


if page == "Home":

    st.title("🌈 외출비서1.0")

    st.markdown(
        f'<div class="date-big">{today_text}</div>',
        unsafe_allow_html=True
    )

    weather_col, route_col, env_col = st.columns(3)

    with weather_col:
        with st.container(border=True):
            st.subheader("오늘의 날씨 🌥️")
            WEATHER_ICONS = {
                "DB00": "☀️",
                "DB01": "☀️",
                "DB02": "🌤️",
                "DB03": "⛅",
                "DB04": "☁️",
                "DB05": "🌧️",
                "DB06": "🌦️",
                "DB07": "⛈️",
                "DB08": "❄️",

                "NB01": "☀️",
                "NB02": "🌤️",
                "NB03": "⛅",
                "NB04": "☁️",

                "NB07": "🌧️",
                "NB08": "🌧️",
                "NB11": "🌨️",
                "NB12": "🌨️",
                "NB13": "❄️",
                "NB14": "🌦️",
                "NB15": "🌧️",
                "NB16": "🌨️",
                "NB17": "🌨️",
                "NB18": "❄️",
                "NB20": "🌦️",
            }
            weather_icon = WEATHER_ICONS.get(weather_code)
            if weather_icon is None:
                if "소나기" in weather_text:
                    weather_icon = "🌦️"
                elif "비" in weather_text:
                    weather_icon = "🌧️"
                elif "눈" in weather_text:
                    weather_icon = "❄️"
                elif "흐림" in weather_text:
                    weather_icon = "☁️"
                elif "구름" in weather_text:
                    weather_icon = "⛅"
                elif "맑음" in weather_text:
                    weather_icon = "☀️"
                else:
                    weather_icon = "🌤️" 
            st.markdown(
                f"""
                <div class="weather-hero">
                    <div class="weather-icon-big">{weather_icon}</div>
                    <div>
                        <p class="metric-big">{temperature}°C</p>
                        <div class="weather-sub">현재 {weather_text} · 체감온도 {feels_like}°C</div>
                    </div>
                </div>
                """,
                unsafe_allow_html=True
            )

            c1, c2 = st.columns(2)

            with c1:
                st.metric("최저기온", f"{temp_min}°C")
                st.metric("강수확률", f"{rain_prob}%")
                st.metric("강수량", f"{rain_amount_mm} mm")
                st.metric("바람", f"{wind_speed} m/s")

            with c2:
                st.metric("최고기온", f"{temp_max}°C")
                st.metric("습도", f"{humidity}%")
                st.metric("PM2.5", f"{pm25} µg/m³")
                st.metric("PM10", f"{pm10} µg/m³")

            st.info(f"현재 날씨 기준 위치: {weather_data.get('location', '기본값')}")

    with route_col:
        with st.container(border=True):
            st.subheader("나의 동선 📍")

            m = folium.Map(
                location=[37.5665, 126.9780],
                zoom_start=11
            )

            st_folium(
                m,
                width=600,
                height=250
            )

            route_exists = any([
                data["home"],
                data["school"],
                data["work"],
                data["etc"]
            ])

            if not route_exists:
                st.markdown(
                    '<p class="empty-route">오늘의 동선을 설정하세요</p>',
                    unsafe_allow_html=True
                )
            else:
                route_items = [
                    ("🔴 집", "home"),
                    ("🔵 학교", "school"),
                    ("🟠 직장", "work"),
                    ("🟢 기타", "etc"),
                ]

                for label, key in route_items:
                    if data[key]:
                        with st.container(border=True):
                            st.markdown(f"### {label}")
                            st.write(data[key])

                            clicked = st.button(
                                "🌤️ 이 위치 날씨 가져오기",
                                key=f"weather_{key}",
                                type="primary",
                                width="stretch"
                            )

                            if clicked:
                                st.write("✅ 버튼 클릭됨")
                                with st.spinner(f"{data[key]} 날씨와 환경지수를 기상청에서 가져오는 중..."):
                                    try:
                                        weather_result, index_result = GetAllWeatherInfo(data[key], headless=True)
                                        st.session_state.weather_data = weather_result
                                        st.session_state.index_data = index_result
                                        st.session_state.route_weather_records[key] = {
                                            "label": label,
                                            "address": data[key],
                                            "weather": weather_result,
                                            "index": index_result,
                                        }
                                        if key not in st.session_state.loaded_route_keys:
                                            st.session_state.loaded_route_keys.append(key)
                                        new_item_details = get_prepare_items_for_conditions(weather_result, index_result, data, label, data[key])
                                        if st.session_state.persistent_items == ["특별히 없음"]:
                                            st.session_state.persistent_items = []
                                        for item, reasons in new_item_details.items():
                                            if item == "단우산" and "장우산" in st.session_state.persistent_items:
                                                continue

                                            if item == "장우산":
                                                if "단우산" in st.session_state.persistent_items:
                                                    st.session_state.persistent_items.remove("단우산")
                                                st.session_state.persistent_item_details.pop("단우산", None)

                                            if item not in st.session_state.persistent_items:
                                                st.session_state.persistent_items.append(item)

                                            if item not in st.session_state.persistent_item_details:
                                                st.session_state.persistent_item_details[item] = []

                                            for reason in reasons:
                                                if reason not in st.session_state.persistent_item_details[item]:
                                                    st.session_state.persistent_item_details[item].append(reason)
                                        st.success(f"{data[key]} 날씨와 환경지수로 업데이트했습니다.")
                                        st.rerun()
                                    except Exception as e:
                                        st.error("날씨/환경지수 정보를 가져오지 못했습니다.")
                                        st.exception(e)

    with env_col:
        with st.container(border=True):
            st.subheader("환경 지수 🌿")

            st.write(f"☀️ 자외선지수: {uv_index}")

            if index_data.get("uv_today_table"):
                st.markdown('<div class="uv-title-small">오늘의 자외선지수</div>', unsafe_allow_html=True)
                st.table(index_data["uv_today_table"])

            st.write(f"🌳 참나무 꽃가루: {oak_pollen}")
            st.write(f"🌲 소나무 꽃가루: {pine_pollen}")
            st.write(f"🦟 모기지수: {mosquito_index}")

    st.divider()

    if outdoor_difficulty is None:
        loaded_count = len(set(st.session_state.loaded_route_keys).intersection(route_keys_to_load))
        total_count = len(route_keys_to_load)
        st.markdown("<div class='difficulty-title'>🚶 외출 난이도</div>", unsafe_allow_html=True)
        st.info(f"동선의 장소들을 모두 클릭하면 외출 난이도가 계산됩니다. ({loaded_count}/{total_count})")
    else:
        marker_pos = outdoor_difficulty * 10
        st.markdown(f"""
        <div class="difficulty-title">🚶 외출 난이도</div>
        <div class="difficulty-wrapper">
            <div class="difficulty-bar">
                <div class="difficulty-marker" style="left: {marker_pos}%;"></div>
            </div>
            <div class="difficulty-scale">
                <span>0</span><span>2</span><span>4</span><span>6</span><span>8</span><span>10</span>
            </div>
        </div>
        <div class="difficulty-score">오늘의 외출 난이도: {outdoor_difficulty:.1f} / 10</div>
        """, unsafe_allow_html=True)

    if outdoor_difficulty is not None and outdoor_difficulty >= 9:
        message = "Insane! 저 같으면 다시 생각해볼지도요!"
        bg_color = "#ffe3e3"
    elif outdoor_difficulty is not None and outdoor_difficulty >= 7:
        message = "Harder! 신경쓸게 많네요..."
        bg_color = "#fff3bf"
    elif outdoor_difficulty is not None and outdoor_difficulty >= 5:
        message = "Hard! 신경쓸게 있네요."
        bg_color = "#d0ebff"
    elif outdoor_difficulty is not None and outdoor_difficulty >= 3:
        message = "Normal! 적당한 난이도예요."
        bg_color = "#d3f9d8"
    else:
        message = "Easy! 몸만 나가도 돼요~!"
        bg_color = "#e7f5ff"

    if outdoor_difficulty is not None:
        st.markdown(
            f"""
            <div class="difficulty-message" style="background-color:{bg_color};">
                {message}
            </div>
            """,
            unsafe_allow_html=True
        )

    st.divider()

    st.markdown(
        '<div class="prepare-title">🎒 준비물</div>',
        unsafe_allow_html=True
    )

    item_details = st.session_state.get("persistent_item_details", {})

    items_html = ""

    for item in items_to_prepare:
        reasons = item_details.get(item, [])

        reason_html = ""
        if item != "특별히 없음" and reasons:
            reason_html = "<br>".join(
                f"<small style='font-size:15px; font-weight:400; color:#64748b;'>{reason}</small>"
                for reason in reasons
            )

        items_html += f"""
        <span class="prepare-item">
            {item}
            <br>
            {reason_html}
        </span>
        """

    st.markdown(items_html, unsafe_allow_html=True)
    
    if len(items_to_prepare) > 3:
        st.markdown(
            '<div class="prepare-final-message">챙길 게 많네요!</div>',
            unsafe_allow_html=True
        )
    elif len(items_to_prepare) > 0 and items_to_prepare != ["특별히 없음"]:
        st.markdown(
            '<div class="prepare-final-message">잘 챙겨서 나가세요!</div>',
            unsafe_allow_html=True  
        )
    else:
        st.markdown(
            '<div class="prepare-final-message">오늘은 챙길 게 없어요!</div>',
            unsafe_allow_html=True
        )

    st.divider()

    st.markdown("""
    ### 📘 환경 지수 기준 안내

    **미세먼지 기준**
    - PM2.5: 좋음 0-15 / 보통 16-35 / 나쁨 36-75 / 매우나쁨 76 이상
    - PM10: 좋음 0-30 / 보통 31-80 / 나쁨 81-150 / 매우나쁨 151 이상

    **자외선지수**
    | 단계 | 지수 범위 | 행동요령 |
    |---|---:|---|
    | 낮음 | 0-2 | 평소처럼 활동 가능 |
    | 보통 | 3-5 | 장시간 외출 시 선크림 권장 |
    | 높음 | 6-7 | 선크림, 모자, 양산 권장 |
    | 매우높음 | 8-10 | 한낮 야외활동 주의 |
    | 위험 | 11 이상 | 가능한 야외활동 줄이기 |

    **꽃가루지수**
    - 3-6월 알레르기는 주로 참나무, 소나무 꽃가루가 유발할 수 있습니다.
    - 꽃가루 알러지가 있는 경우, 참나무 또는 소나무 꽃가루지수가 중간 이상이면 알러지약을 추천합니다.

    **모기지수**
    - 모기지수는 수변부와 거주지가 아닌 야외활동 기준입니다.
    - 0부터 100까지의 값으로, 활동 없음부터 포화 상태까지를 나타냅니다.
    """)
    
elif page == "Today's Location":
    st.title("📍 오늘의 위치")

    col1, col2 = st.columns([3, 1])

    with col1:
        with st.container(border=True):
            st.subheader("오늘 방문할 장소")

            home = st.text_input("집", data["home"])
            school = st.text_input("학교", data["school"])
            work = st.text_input("직장", data["work"])
            etc = st.text_input("기타", data["etc"])

            if st.button("오늘 동선 저장", type="primary"):
                data["home"] = home
                data["school"] = school
                data["work"] = work
                data["etc"] = etc
                save_data(username, data)
                st.session_state.loaded_route_keys = []
                st.session_state.route_weather_records = {}
                st.session_state.persistent_items = []
                st.session_state.persistent_item_details = {}
                st.success("오늘의 위치 정보가 저장되었습니다!")

    with col2:
        with st.container(border=True):
            st.subheader("저장된 동선")

            if not any([data["home"], data["school"], data["work"], data["etc"]]):
                st.markdown(
                    '<p class="empty-route">아직 저장된 동선이 없습니다.</p>',
                    unsafe_allow_html=True
                )
            else:
                if data["home"]:
                    st.write("🔴 집:", data["home"])
                if data["school"]:
                    st.write("🔵 학교:", data["school"])
                if data["work"]:
                    st.write("🟠 직장:", data["work"])
                if data["etc"]:
                    st.write("🟢 기타:", data["etc"])


elif page == "Closet":
    st.title("👕 옷장")

    c1, c2, c3, c4 = st.columns(4)

    with c1:
        with st.container(border=True):
            st.subheader("👕 상의")
            tops = st.multiselect(
                "상의",
                ["반팔", "긴팔", "셔츠", "니트", "후드티"],
                default=data["tops"]
            )

    with c2:
        with st.container(border=True):
            st.subheader("👖 하의")
            bottoms = st.multiselect(
                "하의",
                ["반바지", "청바지", "슬랙스", "트레이닝복"],
                default=data["bottoms"]
            )

    with c3:
        with st.container(border=True):
            st.subheader("🧥 아우터")
            outerwear = st.multiselect(
                "아우터",
                ["바람막이", "가디건", "자켓", "패딩"],
                default=data["outerwear"]
            )

    with c4:
        with st.container(border=True):
            st.subheader("👜 외출 아이템")
            items = st.multiselect(
                "아이템",
                ["단우산", "장우산", "양산", "모기기피제", "알러지약", "마스크", "선크림", "장갑", "목도리", "귀마개"],
                default=data["items"]
            )

    if st.button("옷장 저장", type="primary"):
        data["tops"] = tops
        data["bottoms"] = bottoms
        data["outerwear"] = outerwear
        data["items"] = items
        save_data(username, data)
        st.success("옷장 정보가 저장되었습니다!")
        st.divider()

        st.markdown("""
        ### 🎒 준비물 추천 기준

        - **장우산**: 강수확률 60% 이상이고, 강수량 10mm 이상 또는 풍속 7m/s 이상일 때
        - **단우산**: 강수확률 60% 이상이거나 현재 날씨가 비/소나기 계열일 때
        - **마스크**: 미세먼지 민감도 기준에 따라 PM2.5 또는 PM10이 기준 이상일 때
        - **선크림 / 양산**: 최고기온 25°C 이상이고 자외선지수가 매우높음 또는 위험일 때
        - **모기기피제**: 모기 민감도 기준에 따라 모기지수가 기준 이상일 때
        - **알러지약**: 꽃가루 알러지가 있고 참나무/소나무 꽃가루지수가 중간 이상일 때
        - **목도리**: 기온 8°C 이하 또는 기온 12°C 이하이면서 풍속 6m/s 이상일 때
        - **장갑**: 기온 3°C 이하 또는 기온 7°C 이하이면서 풍속 6m/s 이상일 때
        - **귀마개**: 기온 5°C 이하 또는 기온 8°C 이하이면서 풍속 5m/s 이상일 때
        """)


elif page == "Personal Settings":
    st.title("⚙️ 개인 설정")
    st.markdown('<div class="settings-title">개인 취향 설정</div>', unsafe_allow_html=True)
    st.markdown('<div class="settings-help">알러지 여부와 민감도에 따라 준비물 추천 기준이 달라집니다.</div>', unsafe_allow_html=True)

    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown('<div class="big-check">', unsafe_allow_html=True)
        pollen = st.checkbox("🌿 꽃가루 알러지가 있어요", value=data.get("pollen", False))
        st.markdown('</div>', unsafe_allow_html=True)
    with c2:
        st.markdown('<div class="big-select">', unsafe_allow_html=True)
        dust_sensitivity = st.selectbox("💨 미세먼지 민감도", ["상", "중", "하"], index=["상", "중", "하"].index(data.get("dust_sensitivity", "중")))
        st.markdown('</div>', unsafe_allow_html=True)
    with c3:
        st.markdown('<div class="big-select">', unsafe_allow_html=True)
        mosquito_sensitivity = st.selectbox("🦟 모기에 잘 물리는 정도", ["상", "중", "하"], index=["상", "중", "하"].index(data.get("mosquito_sensitivity", "중")))
        st.markdown('</div>', unsafe_allow_html=True)

    st.markdown('<div class="big-save">', unsafe_allow_html=True)
    if st.button("설정 저장", type="primary", width="stretch"):
        data["pollen"] = pollen
        data["dust_sensitivity"] = dust_sensitivity
        data["mosquito_sensitivity"] = mosquito_sensitivity
        save_data(username, data)
        st.success("개인 설정이 저장되었습니다!")
    st.markdown('</div>', unsafe_allow_html=True)
    st.divider()

    st.markdown("""
    ### ⚙️ 개인 설정이 바꾸는 것

    **꽃가루 알러지**
    - 체크한 경우에만 알러지약 추천이 활성화됩니다.
    - 참나무 또는 소나무 꽃가루지수가 중간 이상이면 알러지약을 추천합니다.

    **미세먼지 민감도**
    - 상: PM2.5 26 이상 또는 PM10 71 이상이면 마스크 추천
    - 중: PM2.5 36 이상 또는 PM10 81 이상이면 마스크 추천
    - 하: PM2.5 46 이상 또는 PM10 91 이상이면 마스크 추천

    **모기에 잘 물리는 정도**
    - 상: 모기지수 25 이상이면 모기기피제 추천
    - 중: 모기지수 50 이상이면 모기기피제 추천
    - 하: 모기지수 70 이상이면 모기기피제 추천
    """)
