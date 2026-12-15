import streamlit as st
import pandas as pd
import psycopg
import numpy as np
import os
from base64 import b64encode
import io
import re
from pathlib import Path
from contextlib import closing
from html import escape
from recipe_view import MENU_BOARD_ORDER, find_menu_photo, menu_board_category

# --- [설정] 관리자 비밀번호 ---
ADMIN_PASSWORD = os.getenv("HAETAN_ADMIN_PASSWORD")

# --- 1. Supabase PostgreSQL 연결 (Streamlit Secrets 사용) ---
APP_DIR = Path(__file__).resolve().parent


class PostgresCursor:
    """기존 앱/보조 모듈의 DB-API 호출을 PostgreSQL에 연결한다."""

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, query, params=None):
        # 보조 모듈 price_update.py의 SQLite NULL-안전 비교를 PostgreSQL 구문으로 변환
        query = re.sub(r"\bIS\s+\?", "IS NOT DISTINCT FROM ?", query, flags=re.I)
        query = query.replace("?", "%s")
        values = params if params is not None else ()
        values = tuple(value.item() if isinstance(value, np.generic) else value for value in values)
        self._cursor.execute(query, values)
        return self

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    def __iter__(self):
        return iter(self._cursor)

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def description(self):
        return self._cursor.description

    def close(self):
        self._cursor.close()


class PostgresConnection:
    """기존 코드의 conn.execute / conn.cursor / with conn 인터페이스 유지."""

    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return PostgresCursor(self._conn.cursor())

    def execute(self, query, params=None):
        return self.cursor().execute(query, params)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def __enter__(self):
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self._conn.__exit__(exc_type, exc_value, traceback)


def get_connection():
    config = st.secrets["connections"]["supabase"]
    return PostgresConnection(psycopg.connect(
        host=config["host"],
        port=int(config["port"]),
        dbname=config["dbname"],
        user=config["user"],
        password=config["password"],
        sslmode="require",
        connect_timeout=10,
    ))


def mark_cost_update(cursor):
    cursor.execute("""
        INSERT INTO app_update_dates (section, updated_on)
        VALUES ('menu_cost', (NOW() AT TIME ZONE 'Asia/Seoul')::date::text)
        ON CONFLICT (section) DO UPDATE SET updated_on = EXCLUDED.updated_on
    """)


def price_update_date(conn):
    return conn.execute(
        "SELECT MAX(to_char(update_date, 'YYYY-MM-DD')) FROM price_history"
    ).fetchone()[0]


def record_price_change(cursor, code, name, old_price, new_price):
    if old_price is None or new_price is None or old_price == new_price:
        return False
    cursor.execute(
        """INSERT INTO price_history (item_code, item_name, old_price, new_price, change_amount)
           VALUES (?, ?, ?, ?, ?)""",
        (code, name, old_price, new_price, new_price - old_price),
    )
    return True

# 💡 [핵심 최적화] 데이터 연산 캐싱 적용
# 이 데코레이터가 붙은 함수는 결과값을 메모리에 저장하여 앱 멈춤 현상을 방지합니다.
@st.cache_data
def calculate_unit_prices():
    conn = get_connection()
    df_ing = pd.read_sql_query("SELECT * FROM ingredients", conn)
    prices = {}
    
    if not df_ing.empty:
        df_ing['item_name'] = df_ing['item_name'].str.strip()
        df_ing['단위당단가'] = (df_ing['supply_price'] / (1 - (df_ing['loss_rate'] / 100))) / df_ing['total_capacity']
        prices = dict(zip(df_ing['item_name'], df_ing['단위당단가']))
    
    df_bom = pd.read_sql_query("SELECT * FROM menu_bom", conn)
    missing_ingredients = set()
    
    if not df_bom.empty:
        df_bom['ingredient_name'] = df_bom['ingredient_name'].str.strip()
        df_bom['menu_name'] = df_bom['menu_name'].str.strip()
        
        all_menu_names = set(df_bom['menu_name'].unique())
        
        for ing in df_bom['ingredient_name'].unique():
            if ing not in prices and ing not in all_menu_names:
                missing_ingredients.add(ing)
                prices[ing] = 0.0 
        
        max_iterations = 7 
        for _ in range(max_iterations):
            is_updated = False
            for menu_name in all_menu_names:
                prep_items = df_bom[df_bom['menu_name'] == menu_name]
                prep_cost = 0
                is_calculable = True
                
                for _, row in prep_items.iterrows():
                    ing_name = row['ingredient_name']
                    qty = row['input_qty']
                    
                    if ing_name in prices:
                        prep_cost += prices[ing_name] * qty
                    else:
                        is_calculable = False
                        break
                        
                if is_calculable:
                    yield_weight = prep_items.iloc[0]['sell_price_or_weight']
                    if yield_weight > 0 and prep_items.iloc[0]['menu_type'] == '프랩':
                        new_price = prep_cost / yield_weight
                    else:
                        new_price = prep_cost
                        
                    if menu_name not in prices or prices[menu_name] != new_price:
                        prices[menu_name] = new_price
                        is_updated = True
            
            if not is_updated:
                break
                
    conn.close()
    return prices, df_bom, list(missing_ingredients)

# --- 2. Streamlit UI 공통 설정 ---
APP_NAME = "해탄 조리·원가"
st.set_page_config(page_title=APP_NAME, page_icon="🦑", layout="wide", initial_sidebar_state="collapsed")

# 💡 [핵심 최적화] 세션 유지(Keep-Alive) 스크립트 삽입
# 브라우저가 열려있는 동안 1분마다 백그라운드 신호를 보내 세션 끊김을 방지합니다.
st.components.v1.html(
    """
    <script>
    setInterval(function() {
        window.parent.postMessage('keepAlive', '*');
    }, 60000);
    </script>
    """,
    height=0, width=0
)

logo = APP_DIR / "logo.png"
if not logo.is_file():
    logo = APP_DIR / "logo.png.jpg"
if logo.is_file():
    st.sidebar.image(str(logo), width=145)
st.sidebar.markdown(f"### {APP_NAME}")

st.sidebar.markdown("---")

input_pw = st.session_state.get("admin_password_input", "")
is_admin = bool(ADMIN_PASSWORD) and input_pw == ADMIN_PASSWORD

franchise_menus = [
    "홈",
    "해탄 메뉴 원가 및 마진표",
    "조리 매뉴얼",
    "식재료단가 · 푸디스트 기준",
]
admin_menus = ["필독 · 관리자 모드 활용", "단가 갱신", "식재료 정보 관리", "원가용 레시피 관리"]
if is_admin and not st.session_state.get("was_admin"):
    st.session_state["admin_menu"] = admin_menus[0]
    st.session_state["view_mode"] = "관리자 전용"
st.session_state["was_admin"] = is_admin
if is_admin:
    view = st.sidebar.radio("화면 선택", ["관리자 전용", "가맹점 화면"], key="view_mode")
else:
    view = "가맹점 화면"
if view == "관리자 전용":
    menu = st.sidebar.radio("[관리자 전용]", admin_menus, key="admin_menu")
else:
    menu = st.session_state.get("franchise_menu", "홈")
    if menu not in franchise_menus:
        menu = "홈"
    with st.sidebar.expander("보는 법"):
        st.markdown(
            "1. **원가 및 마진표**에서 메뉴 행을 눌러 상세를 확인해요. "
            "우리 매장 판매가를 입력해 원가율과 마진을 비교할 수 있어요.\n"
            "2. **조리 매뉴얼**에서 분류와 메뉴 이름을 눌러 조리법을 봐요.\n"
            "3. **식재료단가**에서 현재 단가를 확인해요."
        )

st.sidebar.markdown("---")
with st.sidebar.expander("관리자 로그인"):
    st.text_input("관리자 비밀번호", type="password", key="admin_password_input")
    if is_admin:
        st.success("관리자 모드 활성화됨")
    elif input_pw:
        st.error("관리자 비밀번호를 확인해 주세요.")

st.markdown("""
<style>
.stApp, [data-testid="stSidebar"], [data-baseweb="popover"] {
 color-scheme:light; --ht:#293680; --line:#e5e9f0; --muted:#667188;
 --st-background-color:#fff; --st-secondary-background-color:#f5f6f8;
 --st-text-color:#202535; --st-primary-color:#293680; --st-border-color:#e2e6ee;
 color:#202535; background:#f5f6f8; letter-spacing:-.025em;
}
[data-testid="stHeader"]{background:#f5f6f8!important}
[data-testid="stMainBlockContainer"]{max-width:1230px;padding:4rem 2rem 6rem}
.stApp :is(h1,h2,h3,h4,h5){color:#202535;letter-spacing:-.045em}
.stApp h3{font-size:1.62rem}
.stApp [data-testid="stCaptionContainer"]{color:#616e82}
.stApp :is([data-testid="stForm"],[data-testid="stExpander"] details,[data-testid="stMetric"],
[data-testid="stDataFrame"],[data-testid="stFileUploaderDropzone"],[class*="st-key-panel-"]){
 background:white;border:1px solid #e5e9f0;border-radius:17px}
.stApp [class*="st-key-panel-"]{padding:1.25rem 1.4rem}
.stApp [data-testid="stMetric"]{padding:1rem;overflow-wrap:anywhere}
.stApp [data-testid="stMetricValue"]{color:#293680;font-weight:750;font-size:1.55rem}
.stApp :is([data-baseweb="input"],[data-baseweb="select"]>div,textarea,[data-baseweb="textarea"]){
 background:#fff!important;color:#202535!important;border-radius:11px}
.stApp input, .stApp [data-baseweb="select"] *{color:#202535!important;-webkit-text-fill-color:#202535}
[data-baseweb="popover"] [role="listbox"],[data-baseweb="popover"] [role="option"]{color:#202535;background:white}
[data-baseweb="popover"] [role="option"]:hover{background:#eef0fa}
.stApp button[kind="secondary"],.stApp button[kind="secondaryFormSubmit"]{
 border:1px solid #dfe4ef;border-radius:11px;color:#293680;background:#fff}
.stApp button[kind="primary"],.stApp button[kind="primaryFormSubmit"],.stApp [data-testid="stDownloadButton"] button{
 border:1px solid #293680;border-radius:11px;color:white;background:#293680}
.stApp button:hover{box-shadow:0 2px 7px #29368021}
.stApp button[role="tab"][aria-selected="true"]{color:#293680;font-weight:700}
.stApp [data-baseweb="tab-highlight"]{background:#293680}
.stApp [data-testid="stImage"] img{border-radius:14px}
.stApp [data-testid="stButtonGroup"] button{border-radius:24px;background:#f2f4f8;border-color:transparent;color:#4d596f}
.stApp [data-testid="stButtonGroup"] button:is([aria-pressed="true"],[kind*="Active"],[kind*="Primary"]){background:#293680;color:white}
.stApp :is([data-testid$="RootElement"],[data-testid="stSelectbox"] [role="group"],[data-testid="stNumberInput"] [role="group"]){
 color:#202535!important;background:#f5f6f8!important;border-color:#dfe4ef!important}
.stApp :is([data-testid="stWidgetLabel"],[data-testid="stMetricLabel"],[data-testid="stSelectbox"] [role="group"],[data-testid="stSidebarCollapsedControl"],[data-testid="stExpandSidebarButton"],[data-testid="stHeader"] button,[role="tab"]){color:#293680!important}
.stApp [data-testid="stButtonGroup"] button[aria-checked="true"]{background:#293680!important;color:#fff!important;border-color:#293680!important}
.stApp [data-testid="stButtonGroup"] button p{color:inherit!important}
.stApp [role="tab"][aria-selected="true"]{box-shadow:inset 0 -3px #293680}
.stApp [data-testid="stRadio"] label,.stApp summary,.stApp [data-testid="stCheckbox"] label{color:#202535}
.stApp [data-testid="stCaptionContainer"] p{color:#657086}
.stApp [data-testid="stSidebar"]{background:#fff!important}
.stApp .st-key-panel-nav [data-testid="stColumn"] button {width:100%}
[class*="st-key-price-mobile"]{display:none}
@media(max-width:767px){
 [class*="st-key-price-mobile"]{display:flex!important}
 [class*="st-key-price-desktop"]{display:none!important}
 .ht-row{font-size:.88rem;gap:8px}
 .ht-row img{width:35px;height:35px}
 .stApp [data-testid="stButtonGroup"] [role="radiogroup"]{overflow-x:auto;flex-wrap:nowrap!important;padding-bottom:4px}
}
.st-key-panel-nav [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;gap:.5rem}
.st-key-panel-nav [data-testid="stColumn"]{min-width:0!important;flex:1!important}
.stApp .st-key-panel-nav{padding:.65rem 1rem}
.st-key-panel-nav button{border:none!important;min-height:44px}
.st-key-panel-nav button p{font-weight:700}
.ht-brand{display:flex;align-items:center;gap:.5rem;font:900 1.25rem Arial;color:#293680;letter-spacing:-.04em}
.ht-brand img{width:46px}
.st-key-mobile-brand{display:none}
.stApp [data-testid="stSelectbox"] [role="group"] svg{color:#293680}
.stApp [data-testid="stTabs"] [role="tablist"] [data-testid*="Highlight"]{background:#293680!important}
.ht-title,.pc-cost-category{border-left:4px solid #293680;padding-left:11px;margin:6px 0 12px;font-size:1.1rem;font-weight:750}
.pc-cost-category{display:flex;align-items:center;gap:12px}
.pc-cost-category h4{padding:0;font-size:1.12rem}
.pc-cost-category span,.ht-muted{color:#697387;font-size:.85rem;font-weight:500}
.ht-row{display:flex;justify-content:space-between;align-items:center;gap:12px;border-bottom:1px solid #edf0f5;padding:12px 0;overflow-wrap:anywhere}
.ht-row b:last-child{white-space:nowrap;color:#293680}
.ht-row img{width:48px;height:48px;border-radius:11px;object-fit:cover}
.ht-row span:first-of-type{flex:1}
.ht-track{height:7px;background:#eef0fa;border-radius:10px;overflow:hidden}
.ht-track i{display:block;background:#4758aa;height:100%;border-radius:10px}
.ht-feature{border-radius:16px;overflow:hidden;position:relative;min-height:225px;background:#293680}
.ht-feature img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.ht-feature strong{position:absolute;inset:auto 0 0;padding:48px 20px 18px;background:linear-gradient(transparent,#0d122ade);color:white;font-size:1.35rem}
.mobile-cost-card{background:white;color:#202535}
@media(max-width:767px){
 [data-testid="stMainBlockContainer"]{padding:3.5rem .9rem 7rem}
 .st-key-mobile-brand{display:flex;min-height:54px;background:white;padding:7px 14px;border-radius:15px}
 .st-key-mobile-brand .ht-brand{font-size:1.05rem}
 .st-key-mobile-brand img{width:36px}
 .stApp [class*="st-key-panel-"]{padding:1rem;border-radius:15px}
 .stApp .st-key-panel-nav{position:fixed;inset:auto 0 0;z-index:999;width:100%!important;padding:6px 5px calc(6px + env(safe-area-inset-bottom));border-radius:15px 15px 0 0;box-shadow:0 -4px 18px #1723600c}
 .st-key-panel-nav [data-testid="stHorizontalBlock"]{gap:2px}
 .st-key-panel-nav [data-testid="stColumn"]:first-child{display:none}
 .st-key-panel-nav button{padding:4px!important}
 .st-key-panel-nav button p{font-size:.82rem;white-space:nowrap}
 .stApp [data-testid="stButtonGroup"]>div{flex-wrap:nowrap;overflow-x:auto;max-width:100%}
 .stApp [data-testid="stButtonGroup"] button{white-space:nowrap;flex-shrink:0}
 .stApp h3{font-size:1.35rem}
 .stApp [data-testid="stMetric"]{padding:.7rem}
 .stApp [data-testid="stMetricValue"]{font-size:1.25rem}
}
</style>
""", unsafe_allow_html=True)


@st.cache_data(show_spinner=False, max_entries=64)
def image_uri(path, modified):
    mime = {".png":"png", ".webp":"webp"}.get(path.suffix.lower(), "jpeg")
    return "data:image/" + mime + ";base64," + b64encode(path.read_bytes()).decode("ascii")


def image_tag(path):
    if not path or not path.is_file():
        return ""
    try:
        return f'<img alt="" src="{image_uri(path, path.stat().st_mtime_ns)}">'
    except OSError:
        return ""


def navigate(target, selection=None):
    st.session_state["franchise_menu"] = target
    if selection is not None:
        st.session_state["home_selection"] = selection


if view == "가맹점 화면":
    with st.container(key="mobile-brand"):
        st.markdown(f'<div class="ht-brand">{image_tag(logo)}HAETAN</div>', unsafe_allow_html=True)
    with st.container(key="panel-nav"):
        brand, *links = st.columns([1.3, 1, 1, 1, 1], vertical_alignment="center")
        brand.markdown(f'<div class="ht-brand">{image_tag(logo)}HAETAN</div>', unsafe_allow_html=True)
        for col, target, label in zip(links, franchise_menus, ["홈", "메뉴 원가", "조리 매뉴얼", "식재료 단가"]):
            col.button(label, key=f"nav:{target}", type="primary" if target == menu else "secondary",
                       on_click=navigate, args=(target,), width="stretch")
else:
    with st.container(key="panel-admin"):
        st.markdown(f'<div class="ht-brand">{image_tag(logo)}HAETAN <span class="ht-muted">본사 관리자</span></div>',
                    unsafe_allow_html=True)
        tabs = st.columns(4)
        for col, label, target in zip(tabs, ["활용 안내", "단가 갱신", "식재료 관리", "레시피 관리"], admin_menus):
            col.button(label, key=f"admin-nav:{target}", type="primary" if menu == target else "secondary",
                       on_click=st.session_state.update, args=({"admin_menu": target},), width="stretch")

OYSTER_COST_ESTIMATES = {
    "꽃삼겹 오징어굴보쌈": (43000, 17377),
    "알배기 굴초무침": (22000, 7821),
    "통영 생굴 단품": (13000, 3050),
}


def show_oyster_costs(expanded=False):
    def rate_text(cost, price):
        tenths = (cost * 2000 + price) // (2 * price)
        return f"{tenths / 10:.1f}%"

    with st.expander("시즌 메뉴 · 통영굴 3종", expanded=expanded):
        st.caption("11월 판매 재개 · B타입 기준판매가 · 공지 원가 기준 (생굴 13,000원/kg)")
        rows = [
            {
                "메뉴": name,
                "기준판매가": f"{price:,}원",
                "참고 이론원가": f"약 {cost:,}원",
                "원가율": rate_text(cost, price),
            }
            for name, (price, cost) in OYSTER_COST_ESTIMATES.items()
        ]
        with st.container(key="cost-desktop-oyster"):
            st.table(pd.DataFrame(rows))
        with st.container(key="cost-mobile-oyster"):
            mobile_rows = [
                {
                    "메뉴명": name, "적용 판매가(원)": price, "총 원가(원)": cost,
                    "예상 마진(원)": price - cost,
                    "원가율(%)": float(rate_text(cost, price).rstrip("%")),
                }
                for name, (price, cost) in OYSTER_COST_ESTIMATES.items()
            ]
            st.markdown(mobile_cost_list(pd.DataFrame(mobile_rows)), unsafe_allow_html=True)
        name = st.radio("판매가를 비교할 굴 메뉴", list(OYSTER_COST_ESTIMATES), horizontal=True)
        photo = find_menu_photo(name)
        if photo:
            st.image(str(photo), caption=name, width=280)
        price, cost = OYSTER_COST_ESTIMATES[name]
        actual = st.number_input(
            "우리 매장 판매가(원)", min_value=0, value=price, step=1000,
            key=f"oyster_price:{name}",
        )
        if actual > 0:
            rate, margin = st.columns(2)
            rate.metric("원가율", rate_text(cost, actual))
            margin.metric("판매가 − 참고 이론원가", f"{actual - cost:,}원")


def mobile_cost_list(frame):
    cards = []
    for row in frame.to_dict("records"):
        name = escape(str(row["메뉴명"]))
        price = row["적용 판매가(원)"]
        rate = row["원가율(%)"]
        margin = row["예상 마진(원)"]
        price_text = f"{price:,}원" if price > 0 else "판매가 미등록"
        rate_text = f"{rate:.1f}%" if pd.notna(rate) else "—"
        margin_text = f"{margin:,.0f}원" if pd.notna(margin) else "—"
        cards.append(
            '<details class="mobile-cost-card">'
            f'<summary><strong>{name}</strong><span>{price_text}<b>원가율 {rate_text}</b></span></summary>'
            f'<div>총 원가 <strong>{row["총 원가(원)"]:,}원</strong></div>'
            f'<div>예상 마진 <strong>{margin_text}</strong></div></details>'
        )
    return "".join(cards)


def show_menu_cost_detail(selected_m_name, df_bom, price_dict, unit_prices, scope="pc"):
    menu_data = df_bom[df_bom['menu_name'] == selected_m_name]
    default_price = int(price_dict.get(selected_m_name, 0))

    st.markdown(f"#### {selected_m_name} · 판매가 비교")

    simulated_price = st.number_input(
        f"실제 판매가 입력 (현재 적용가: {default_price:,}원)", 
        min_value=0, value=default_price, step=1000,
        format="%d", 
        key=f"sim_{scope}_{selected_m_name}"
    )

    st.caption("입력한 판매가는 비교용이며 기준 판매가에 반영되지 않습니다.")

    img_col, data_col = st.columns([1, 2])

    with img_col:
        photo = find_menu_photo(selected_m_name)
        if photo:
            st.image(str(photo), caption=selected_m_name, width="stretch")
        else:
            st.markdown(
                f"<div style='background-color:#e5e7eb; height:200px; display:flex; align-items:center; justify-content:center; border-radius:10px;'><p style='color:#6b7280; text-align:center; font-size:14px; margin:0;'>📷 이미지가 없습니다</p></div>", 
                unsafe_allow_html=True
            )

    with data_col:
        total_cost = 0
        recipe_details = []
        for _, row in menu_data.iterrows():
            ing_name = row['ingredient_name']
            qty = row['input_qty']
            remarks_text = row['remarks'] if pd.notna(row['remarks']) else ""
            unit_p = unit_prices.get(ing_name, 0.0) 
            cost = unit_p * qty
            total_cost += cost

            recipe_details.append({
                "식재료/프랩명": ing_name,
                "비고(설명)": remarks_text,
                "투입량": qty,
                "1단위당 단가(원)": unit_p,
                "발생 원가(원)": cost
            })
        st.dataframe(pd.DataFrame(recipe_details).style.format({
            "투입량": "{:,.1f}", 
            "1단위당 단가(원)": lambda value: f"{int(value):,}",
            "발생 원가(원)": lambda value: f"{int(value):,}"
        }), hide_index=True, width="stretch")

    if simulated_price > 0:
        cost_rate = (total_cost / simulated_price) * 100
        margin = simulated_price - total_cost

        st.markdown("---")
        m1, m2, m3 = st.columns(3)
        m1.metric(label="총 투입 원가", value=f"{int(total_cost):,} 원")
        m2.metric(label=f"실제 마진 ({simulated_price:,}원 판매시)", value=f"{int(margin):,} 원")
        m3.metric(label="최종 원가율", value=f"{cost_rate:.1f} %", delta=f"{30 - cost_rate:.1f}% (안정권 30% 기준)", delta_color="inverse")


# --- 기능 1: 전체 메뉴 종합 요약 분석표 ---
def menu_summary(df_bom, price_dict, unit_prices):
    sales_menus_df = df_bom[df_bom['menu_type'] != '프랩']
    final_menus = sales_menus_df['menu_name'].unique()

    summary_data = []

    for m_name in final_menus:
        menu_data = df_bom[df_bom['menu_name'] == m_name]
        menu_category = menu_board_category(menu_data.iloc[0]['menu_type'], m_name) 
        if menu_category is None:
            continue
        sell_price = price_dict.get(m_name, 0.0) 

        total_cost = 0
        for _, row in menu_data.iterrows():
            ing_name = row['ingredient_name']
            qty = row['input_qty']
            unit_p = unit_prices.get(ing_name, 0.0)
            total_cost += unit_p * qty

        margin = sell_price - total_cost
        cost_rate = (total_cost / sell_price * 100) if sell_price > 0 else None

        summary_data.append({
            "카테고리": menu_category,
            "메뉴명": m_name,
            "적용 판매가(원)": int(sell_price),
            "총 원가(원)": int(total_cost),
            "예상 마진(원)": int(margin) if sell_price > 0 else None,
            "원가율(%)": round(cost_rate, 1) if cost_rate is not None else None
        })

    return summary_data


def show_home():
    st.subheader("매장 운영 현황")
    unit_prices, bom, missing = calculate_unit_prices()
    with closing(get_connection()) as conn:
        prices = dict(conn.execute("SELECT menu_name, sell_price FROM menu_prices").fetchall())
        updated = price_update_date(conn)
        changes = conn.execute("""
            SELECT item_name, new_price, change_amount FROM price_history
            WHERE item_code ~ '^F[0-9]' ORDER BY update_date DESC, id DESC LIMIT 5
        """).fetchall()
    st.caption(f"해탄 가맹점  ·  최근 단가 변경 {updated or '기록 없음'}")
    if missing:
        st.warning("미등록 식재료는 0원으로 계산됩니다. " + ", ".join(sorted(missing)))
    data = pd.DataFrame(menu_summary(bom, prices, unit_prices)) if not bom.empty else pd.DataFrame()
    left, right = st.columns([1.6, 1], gap="medium")
    with left, st.container(key="panel-rates"):
        st.markdown("#### 메뉴 평균 원가율")
        if data.empty or not data["원가율(%)"].notna().any():
            st.info("판매가가 등록된 메뉴가 없습니다.")
        else:
            valid = data.dropna(subset=["원가율(%)"])
            average = valid["원가율(%)"].mean()
            st.metric("판매가 등록 메뉴 " + str(len(valid)) + "개 기준", f"{average:.1f}%")
            bars = []
            for category, rate in valid.groupby("카테고리")["원가율(%)"].mean().items():
                bars.append(f'<div class="ht-row"><span>{escape(category)}</span><b>{rate:.1f}%</b></div>'
                            f'<div class="ht-track"><i style="width:{max(0,min(rate,100)):.2f}%"></i></div>')
            st.markdown("".join(bars), unsafe_allow_html=True)
    with right, st.container(key="panel-feature"):
        st.markdown("#### 조리 매뉴얼")
        from recipe_view import RECIPE_FOLDER, recipe_display_category
        files = sorted(p for p in RECIPE_FOLDER.glob("*/*/레시피.json") if recipe_display_category(p))
        featured = [p for p in files if find_menu_photo(p.parent.name.replace("／", "/"))]
        featured.sort(key=lambda p: p.parent.name != "돌판오징어2인")
        if featured:
            chosen = st.selectbox("완성사진 선택", featured, format_func=lambda p: p.parent.name.replace("／", "/"),
                                  label_visibility="collapsed", key="featured-menu")
            name = chosen.parent.name.replace("／", "/")
            st.markdown(f'<div class="ht-feature">{image_tag(find_menu_photo(name))}<strong>{escape(name)}</strong></div>',
                        unsafe_allow_html=True)
            st.button("조리법 보기  →", on_click=navigate, args=(franchise_menus[2], str(chosen)), width="stretch")
        else:
            st.button("조리 매뉴얼 열기", on_click=navigate, args=(franchise_menus[2],))
    with left, st.container(key="panel-profit"):
        st.markdown("#### 메뉴별 수익성")
        if not data.empty:
            rows = []
            for row in data.dropna(subset=["원가율(%)"]).head(5).to_dict("records"):
                name = row["메뉴명"]
                rows.append(f'<div class="ht-row">{image_tag(find_menu_photo(name))}<span>{escape(name)}'
                            f'<br><small class="ht-muted">판매가 {row["적용 판매가(원)"]:,}원</small></span>'
                            f'<b>{row["원가율(%)"]:.1f}%</b><b>{row["예상 마진(원)"]:,.0f}원</b></div>')
            if rows:
                st.caption("메뉴명  ·  원가율  ·  예상 마진")
                st.markdown("".join(rows), unsafe_allow_html=True)
        st.button("메뉴 원가 전체 보기", on_click=navigate, args=(franchise_menus[1],), width="stretch")
    with right, st.container(key="panel-changes"):
        st.markdown("#### 식재료 단가 변동")
        if not changes:
            st.caption("단가 변경 기록이 없습니다.")
        for name, price, amount in changes:
            color = "#a12a35" if (amount or 0)>0 else "#087a63" if amount else "#697387"
            change = f"{amount:+,.0f}원" if amount is not None else "—"
            current = f"{price:,.0f}원" if price is not None else "—"
            st.markdown(f'<div class="ht-row"><span>{escape(str(name))}</span><b>{current}<br>'
                        f'<small style="color:{color}">{change}</small></b></div>', unsafe_allow_html=True)
        st.button("식재료 단가 전체 보기", on_click=navigate, args=(franchise_menus[3],), width="stretch")


if menu == "홈":
    show_home()
elif menu == "필독 · 관리자 모드 활용":
    st.subheader("필독 · 관리자 모드 활용")
    st.markdown("""
 ### 매월 한 번 · 푸디스트 단가 갱신

 1. 푸디스트에서 즐겨찾기 엑셀을 내려받아요.
 2. **단가 갱신** 화면에 엑셀을 업로드하고 포장 규격과 가격을 확인해요.
 3. 변경할 품목을 선택하고 **저장** 버튼을 눌러요.
 4. **식재료단가 · 푸디스트 기준** 화면에서 변경 결과를 확인해요.

 **식재료 단가, 메뉴 원가 구성, 기준 판매가와 변동 이력은 Supabase에 직접 저장됩니다.**
 SQLite DB 파일을 다운로드하거나 GitHub에 다시 업로드할 필요가 없습니다.

 **주의:** 조리 매뉴얼의 사진 및 설명 편집은 별도 파일 방식이므로 현재 배포 환경에서는
 재배포 후 보존되지 않을 수 있습니다. 해당 자료는 별도로 관리해 주세요.
""")

elif menu == "해탄 메뉴 원가 및 마진표":
    with st.container(key="pc-cost-heading"):
        st.subheader("메뉴 원가 및 마진")
    with closing(get_connection()) as conn:
        saved_date = conn.execute(
            "SELECT updated_on FROM app_update_dates WHERE section='menu_cost'"
        ).fetchone()
        dates = [date for date in (saved_date[0] if saved_date else None, price_update_date(conn)) if date]
    st.caption(f"업데이트 날짜 · {max(dates) if dates else '기록 없음'}")
    if is_admin:
        st.markdown("전체 메뉴의 마진을 분석합니다. **판매가(원)를 더블클릭하여 수정한 뒤 반드시 아래의 [저장하기] 버튼을 누르세요.**")
    else:
        st.caption("메뉴를 선택해 원가를 확인하고 우리 매장 판매가로 마진을 비교하세요.")
    
    unit_prices, df_bom, missing_ings = calculate_unit_prices()
    
    if missing_ings:
        st.warning(f"⚠️ **[알림] 마스터 DB에 없어서 0원으로 임시 연산된 식재료:** {', '.join(missing_ings)}")

    if df_bom.empty:
        st.warning("레시피 DB가 비어있습니다.")
    else:
        conn = get_connection()
        df_prices = pd.read_sql_query("SELECT * FROM menu_prices", conn)
        conn.close()
        price_dict = dict(zip(df_prices['menu_name'], df_prices['sell_price']))

        summary_data = menu_summary(df_bom, price_dict, unit_prices)
        if summary_data:
            df_summary = pd.DataFrame(summary_data)
            
            category_order = {category: index for index, category in enumerate(MENU_BOARD_ORDER)}
            df_summary['sort_key'] = df_summary['카테고리'].map(category_order).fillna(99)
            df_summary = df_summary.sort_values(by=['sort_key', '메뉴명']).drop(columns=['sort_key'])

            with st.container(key="panel-filter"):
                term = st.text_input("메뉴명 검색", placeholder="메뉴명 검색", label_visibility="collapsed", key="cost-search").strip()
                category = st.pills("분류", ["전체", *df_summary["카테고리"].unique()], default="전체",
                                    key="cost-category", label_visibility="collapsed") or "전체"
            filtered = df_summary[df_summary["메뉴명"].str.contains(term, regex=False, case=False)]
            if category != "전체":
                filtered = filtered[filtered["카테고리"] == category]
            if filtered.empty:
                st.info("검색 결과가 없습니다. 검색어나 분류를 변경하세요.")

            def color_cost_rate(val):
                if pd.isna(val):
                    return ""
                if val >= 35.0:
                    return 'background-color: #ffe6e6; color: #cc0000; font-weight: bold;'
                elif val <= 30.0:
                    return 'background-color: #e6f2ff; color: #0066cc; font-weight: bold;'
                return ''
                
            st.markdown("""
                <style>
                [class*="st-key-cost-mobile-"] {display:none}
                @media (max-width: 767px) {
                    [class*="st-key-cost-desktop-"] {display:none !important}
                    [class*="st-key-cost-mobile-"] {display:flex !important}
                    .mobile-cost-card {border:1px solid rgba(128,128,128,.3);border-radius:10px;margin:0 0 .5rem;padding:.7rem .8rem}
                    .mobile-cost-card summary {cursor:pointer;min-height:44px;overflow-wrap:anywhere;font-size:1rem}
                    .mobile-cost-card summary span {display:flex;justify-content:space-between;gap:.5rem;margin-top:.25rem;font-size:.92rem}
                    .mobile-cost-card div {display:flex;justify-content:space-between;gap:.5rem;padding-top:.4rem}
                }
                </style>
            """, unsafe_allow_html=True)
            with st.container(key="cost-desktop-help"):
                st.caption("표에서 메뉴를 선택하면 아래에 원가 상세와 판매가 비교가 열립니다.")
            with st.container(key="cost-mobile-help"):
                st.caption("메뉴 이름을 누르면 원가와 마진이 펼쳐집니다.")
            if not filtered.empty:
                with st.container(key="cost-mobile-simulator"):
                    with st.expander("원가 상세 · 우리 매장 판매가 비교"):
                        name = st.selectbox("메뉴 선택", filtered["메뉴명"].tolist(), key="mobile_cost_menu")
                        show_menu_cost_detail(name, df_bom, price_dict, unit_prices, "mobile")
            for group, visible in filtered.groupby("카테고리", sort=False):
                st.markdown(
                    f'<div class="pc-cost-category"><h4>{escape(group)}</h4>'
                    f'<span>메뉴 {len(visible)}개</span></div>',
                    unsafe_allow_html=True,
                )
                visible = visible.reset_index(drop=True)
                with st.container(key=f"cost-mobile-list-{group}"):
                    st.markdown(mobile_cost_list(visible), unsafe_allow_html=True)
                styled_df = visible.drop(columns=["카테고리"]).style.format({
                    "적용 판매가(원)": lambda value: f"{value:,}" if value > 0 else "미등록",
                    "총 원가(원)": "{:,}",
                    "예상 마진(원)": "{:,.0f}",
                    "원가율(%)": "{:.1f}",
                }, na_rep="—").map(color_cost_rate, subset=["원가율(%)"]).set_properties(
                    subset=["메뉴명"], **{"font-weight": "bold"}
                )
                with st.container(key=f"cost-desktop-table-{group}"):
                    selection = st.dataframe(
                        styled_df, hide_index=True, width="stretch",
                        on_select="rerun", selection_mode="single-row", key=f"cost_overview:{group}:{term}:{category}",
                        height=43 + 42 * len(visible), row_height=42,
                        column_config={
                            "메뉴명": st.column_config.TextColumn("메뉴명", width=240),
                            "적용 판매가(원)": st.column_config.Column("판매가 (원)", width=115),
                            "총 원가(원)": st.column_config.Column("이론원가 (원)", width=115),
                            "예상 마진(원)": st.column_config.Column("예상 마진 (원)", width=115),
                            "원가율(%)": st.column_config.Column("원가율 (%)", width=95),
                        },
                    )
                    if selection.selection.rows:
                        row_index = selection.selection.rows[0]
                        if row_index < len(visible):
                            show_menu_cost_detail(visible.iloc[row_index]["메뉴명"], df_bom, price_dict, unit_prices)

            if is_admin:
                with st.expander("기준 판매가 수정"):
                    edited_df = st.data_editor(
                        df_summary,
                        column_config={
                            "카테고리": st.column_config.TextColumn("분류", disabled=True),
                            "메뉴명": st.column_config.TextColumn("메뉴명", disabled=True),
                            "적용 판매가(원)": st.column_config.NumberColumn("적용 판매가(원)", disabled=not is_admin, format="%d"),
                            "총 원가(원)": st.column_config.TextColumn("총 원가(원)", disabled=True),
                            "예상 마진(원)": st.column_config.TextColumn("예상 마진(원)", disabled=True),
                            "원가율(%)": st.column_config.TextColumn("원가율(%)", disabled=True)
                        },
                        width="stretch", hide_index=True
                    )
                    if st.button("💾 수정한 판매가 DB에 저장하기 (클릭 필수)"):
                        conn = get_connection()
                        cursor = conn.cursor()
                        for _, row in edited_df.iterrows():
                            cursor.execute("INSERT INTO menu_prices (menu_name, sell_price) VALUES (?, ?) ON CONFLICT (menu_name) DO UPDATE SET sell_price = EXCLUDED.sell_price", (row['메뉴명'], row['적용 판매가(원)']))
                        mark_cost_update(cursor)
                        conn.commit()
                        conn.close()
                        st.cache_data.clear() # 💡 데이터 변경 시 캐시 삭제
                        st.success("판매가가 성공적으로 변경 및 재계산되었습니다.")
                        st.rerun()
        else:
            st.info("현재 등록된 판매 메뉴가 없습니다.")

    show_oyster_costs(expanded=True)

# --- 기능 2: 메뉴별 원가/마진 분석 ---
elif menu == "조리 매뉴얼":
    from recipe_view import show_recipes

    show_recipes(st, get_connection, is_admin)

elif menu == "원가용 레시피 관리":
    st.subheader("원가용 레시피 관리")
    st.caption("판매 메뉴와 프랩의 원가 구성을 관리합니다.")
    
    if not is_admin:
        st.info("⚠️ 레시피 파일 업로드 및 데이터 덮어쓰기는 **관리자만 가능**합니다. (좌측 메뉴에서 비밀번호 입력)")
    
    st.markdown("💡 판매용 메뉴의 '프랩완성중량(판매가)' 칸에 **판매가격(예: 26000)**을 적으면 초기 가격으로 셋팅됩니다.")
    
    template_df = pd.DataFrame({
        '메뉴분류': ['최종메뉴', '프랩', '점심특선'],
        '메뉴명': ['돌판오징어(2인)', '해탄 비법소스', '해탄 점심특선'],
        '프랩완성중량(판매가)': [26000, 5000, 12000],
        '구성_식재료명': ['오징어', '고춧가루', '돌판오징어(2인)'],
        '투입량(g/EA)': [300, 500, 1],
        '비고': ['고정 판매가를 적으면 자동연동', '프랩은 완성무게(g) 입력', '']
    })
    
    csv_buffer = template_df.to_csv(index=False).encode('utf-8-sig')
    st.download_button(
        label="📥 [클릭] 신규 카테고리/판매가 반영 엑셀(CSV) 양식 다운로드",
        data=csv_buffer,
        file_name="해탄_레시피_카테고리및판매가적용양식.csv",
        mime="text/csv",
    )
    
    if is_admin:
        with st.expander("📂 엑셀 파일로 레시피 일괄 덮어쓰기 (관리자 전용)"):
            uploaded_bom = st.file_uploader("메뉴 레시피 엑셀(CSV) 업로드", type=["xlsx", "csv"])
            if uploaded_bom:
                try:
                    df_upload = pd.read_excel(uploaded_bom) if uploaded_bom.name.lower().endswith(".xlsx") else pd.read_csv(uploaded_bom)
                    df_upload.columns = df_upload.columns.str.strip()
                    df_upload = df_upload.dropna(how="all")
                    qty_col = next((col for col in ("투입량(g)", "투입량(g/EA)") if col in df_upload), None)
                    weight_col = next((col for col in ("프랩완성중량(판매가)", "프랩완성중량(g)", "판매가(완성중량)") if col in df_upload), None)
                    required = ["메뉴분류", "메뉴명", "구성_식재료명"]
                    if df_upload.empty or not qty_col or not weight_col or not all(col in df_upload for col in required):
                        raise ValueError("레시피 표준양식의 열 이름과 데이터가 있는지 확인해 주세요.")
                    if (df_upload[required].fillna("").astype(str).apply(lambda col: col.str.strip()) == "").any().any():
                        raise ValueError("메뉴분류, 메뉴명, 구성 식재료명이 비어 있는 행을 확인해 주세요.")
                    quantities = pd.to_numeric(df_upload[qty_col], errors="coerce")
                    raw_weights = df_upload[weight_col].fillna(0)
                    weights = pd.to_numeric(raw_weights, errors="coerce")
                    if (quantities.isna() | (quantities < 0) | (quantities == float("inf"))).any():
                        raise ValueError("투입량을 0 이상의 숫자로 입력해 주세요.")
                    if (weights.isna() | (weights < 0) | (weights == float("inf"))).any():
                        raise ValueError("프랩 완성중량과 판매가를 0 이상의 숫자로 입력해 주세요.")
                    df_upload = df_upload.assign(**{qty_col: quantities, weight_col: weights})
                    if "비고" not in df_upload:
                        df_upload["비고"] = ""
                except ValueError as error:
                    st.error(f"레시피 파일 확인 필요 · {error}")
                except Exception:
                    st.error("레시피 파일을 열 수 없습니다. 엑셀 또는 CSV 파일을 확인해 주세요.")
                else:
                    st.caption(f"반영 대상 {len(df_upload):,}줄")
                    if st.button("⚠️ 기존 레시피를 모두 지우고 이 엑셀 데이터로 덮어쓰기"):
                        with closing(get_connection()) as conn, conn:
                            cursor = conn.cursor()
                            cursor.execute("DELETE FROM menu_bom")
                            for _, row in df_upload.iterrows():
                                remarks_val = str(row['비고']) if pd.notna(row['비고']) else ""
                                menu_cat = str(row['메뉴분류']).strip()
                                m_name = str(row['메뉴명']).strip()
                                ing_name = str(row['구성_식재료명']).strip() 
                                w_val = float(row[weight_col]) if pd.notna(row[weight_col]) else 0.0
                        
                                if menu_cat != '프랩':
                                    if w_val > 0:
                                        cursor.execute("INSERT INTO menu_prices (menu_name, sell_price) VALUES (?, ?) ON CONFLICT (menu_name) DO UPDATE SET sell_price = EXCLUDED.sell_price", (m_name, w_val))
                                    else:
                                        cursor.execute("INSERT INTO menu_prices (menu_name, sell_price) VALUES (?, 0) ON CONFLICT (menu_name) DO NOTHING", (m_name,))

                                cursor.execute("""
                                    INSERT INTO menu_bom (menu_type, menu_name, sell_price_or_weight, ingredient_name, input_qty, remarks)
                                    VALUES (?, ?, ?, ?, ?, ?)
                                """, (menu_cat, m_name, w_val, ing_name, row[qty_col], remarks_val))
                            mark_cost_update(cursor)
                        st.cache_data.clear()
                        st.rerun()

    conn = get_connection()
    df_bom_view = pd.read_sql_query("SELECT id, menu_type, menu_name, sell_price_or_weight, ingredient_name, input_qty, remarks FROM menu_bom", conn)
    conn.close()

    if not df_bom_view.empty:
        st.markdown("#### 📋 현재 등록된 레시피 상세 내역")
        edited_bom = st.data_editor(
            df_bom_view,
            column_config={
                "id": None, 
                "menu_type": st.column_config.SelectboxColumn("메뉴분류", options=["프랩", "최종메뉴", "점심특선", "추가메뉴", "사이드", "주류/음료"], disabled=not is_admin),
                "menu_name": st.column_config.TextColumn("메뉴명", disabled=not is_admin),
                "sell_price_or_weight": st.column_config.NumberColumn("프랩완성중량(판매가)", format="%d", disabled=not is_admin),
                "ingredient_name": st.column_config.TextColumn("구성 식재료명", disabled=not is_admin),
                "input_qty": st.column_config.NumberColumn("투입량(g/EA)", format="%.1f", disabled=not is_admin),
                "remarks": st.column_config.TextColumn("비고", disabled=not is_admin)
            },
            num_rows="dynamic" if is_admin else "fixed", width="stretch"
        )
        if is_admin:
            if st.button("저장: 수정된 레시피 표 내용 반영하기"):
                conn = get_connection()
                cursor = conn.cursor()
                cursor.execute("DELETE FROM menu_bom")
                for _, row in edited_bom.iterrows():
                    if pd.notna(row['menu_name']) and pd.notna(row['ingredient_name']):
                        remarks_val = str(row['remarks']) if pd.notna(row['remarks']) else ""
                        m_name = str(row['menu_name']).strip()
                        menu_cat = str(row['menu_type']).strip()
                        ing_name = str(row['ingredient_name']).strip()
                        w_val = float(row['sell_price_or_weight'])
                        
                        if menu_cat != '프랩':
                            if w_val > 0:
                                cursor.execute("INSERT INTO menu_prices (menu_name, sell_price) VALUES (?, ?) ON CONFLICT (menu_name) DO UPDATE SET sell_price = EXCLUDED.sell_price", (m_name, w_val))
                            else:
                                cursor.execute("INSERT INTO menu_prices (menu_name, sell_price) VALUES (?, 0) ON CONFLICT (menu_name) DO NOTHING", (m_name,))
                                
                        cursor.execute("""
                            INSERT INTO menu_bom (menu_type, menu_name, sell_price_or_weight, ingredient_name, input_qty, remarks)
                            VALUES (?, ?, ?, ?, ?, ?)
                        """, (menu_cat, m_name, w_val, ing_name, row['input_qty'], remarks_val))
                mark_cost_update(cursor)
                conn.commit()
                conn.close()
                st.cache_data.clear() # 💡 데이터 변경 시 캐시 삭제
                st.success("레시피가 안전하게 수정되었습니다.")
                st.rerun()

# --- 기능 4: 식재료 DB 마스터 관리 ---
elif menu == "식재료 정보 관리":
    st.subheader("식재료 정보 관리")
    st.caption("본사 기준 단가와 포장 규격을 관리합니다.")
    
    if is_admin:
        with st.expander("➕ 신규 식재료 개별 등록 (수동)"):
            with st.form("new_item_form"):
                col1, col2, col3, col4 = st.columns(4)
                with col1:
                    item_code = st.text_input("상품코드")
                    item_name = st.text_input("상품명")
                with col2:
                    tax_type = st.selectbox("세금 유형", ["과세", "면세"])
                    supply_price = st.number_input("공급가(원)", min_value=0.0, step=100.0)
                with col3:
                    loss_rate = st.number_input("손실률(%)", min_value=0.0, max_value=100.0, step=0.1)
                    total_capacity = st.number_input("총용량(g)", min_value=1.0, value=1000.0)
                with col4:
                    unit_type = st.selectbox("단위", ["g", "EA", "ml"]) 
                
                if st.form_submit_button("식재료 DB에 추가"):
                    if item_code and item_name:
                        conn = get_connection()
                        cursor = conn.cursor()
                        cursor.execute("""
                            INSERT INTO ingredients (item_code, item_name, tax_type, supply_price, loss_rate, total_capacity, unit)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT (item_code) DO UPDATE SET
                              item_name = EXCLUDED.item_name,
                              tax_type = EXCLUDED.tax_type,
                              supply_price = EXCLUDED.supply_price,
                              loss_rate = EXCLUDED.loss_rate,
                              total_capacity = EXCLUDED.total_capacity,
                              unit = EXCLUDED.unit
                        """, (item_code.strip(), item_name.strip(), tax_type, supply_price, loss_rate, total_capacity, unit_type))
                        conn.commit()
                        conn.close()
                        st.cache_data.clear() # 💡 데이터 변경 시 캐시 삭제
                        st.success(f"[{item_name}] 저장 완료!")
                        st.rerun()
                    else:
                        st.error("상품코드와 상품명을 모두 입력해주세요.")
    else:
        st.info("💡 식재료 신규 등록 및 수정은 **관리자 모드**에서만 가능합니다.")

    conn = get_connection()
    df = pd.read_sql_query("SELECT * FROM ingredients", conn)
    
    if not df.empty:
        df['수율적용단가'] = df['supply_price'] / (1 - (df['loss_rate'] / 100))
        df['최종단가(g당)'] = df['수율적용단가'] / df['total_capacity']
        
        search_query = st.text_input("🔍 식재료 검색 (상품명 또는 코드)", placeholder="검색어를 입력하세요")
        display_df = df[df['item_name'].str.contains(search_query, case=False, na=False) | df['item_code'].str.contains(search_query, case=False, na=False)] if search_query else df
            
        edited_df = st.data_editor(
            display_df[['item_code', 'item_name', 'tax_type', 'supply_price', 'loss_rate', 'total_capacity', 'unit', '최종단가(g당)']],
            column_config={
                "item_code": st.column_config.TextColumn("상품코드", disabled=True), 
                "item_name": st.column_config.TextColumn("상품명", disabled=not is_admin), 
                "tax_type": st.column_config.TextColumn("세금유형", disabled=not is_admin),
                "supply_price": st.column_config.NumberColumn("공급가(원)", format="%d 원", disabled=not is_admin), 
                "loss_rate": st.column_config.NumberColumn("손실률(%)", disabled=not is_admin), 
                "total_capacity": st.column_config.NumberColumn("총용량(g)", disabled=not is_admin), 
                "unit": st.column_config.TextColumn("단위", disabled=True),
                "최종단가(g당)": st.column_config.NumberColumn("단위당 단가", format="%d 원", disabled=True)
            },
            num_rows="dynamic" if is_admin else "fixed", width="stretch"
        )
        
        if is_admin:
            if st.button("🔄 수정된 데이터 반영"):
                with closing(conn), conn:
                    cursor = conn.cursor()
                    for _, row in edited_df.iterrows():
                        code = row["item_code"]
                        name = row["item_name"].strip()
                        price = float(row["supply_price"]) if pd.notna(row["supply_price"]) else None
                        old = cursor.execute(
                            "SELECT supply_price FROM ingredients WHERE item_code=?", (code,)
                        ).fetchone()
                        if old is None:
                            continue
                        if price is None:
                            price = old[0]
                        cursor.execute("""
                            UPDATE ingredients SET item_name=?, tax_type=?, supply_price=?, loss_rate=?, total_capacity=? WHERE item_code=?
                        """, (name, row["tax_type"], price, row["loss_rate"], row["total_capacity"], code))
                        record_price_change(cursor, code, name, old[0], price)
                    mark_cost_update(cursor)
                st.cache_data.clear() # 💡 데이터 변경 시 캐시 삭제
                st.success("동기화 완료!")
                st.rerun()
    conn.close()

# --- 기능 5: 푸디스트 및 외부식재료 DB 동기화 ---
elif menu == "단가 갱신":
    st.subheader("단가 갱신")
    if is_admin:
        from price_update import show_price_update

        show_price_update(st, get_connection, record_price_change, mark_cost_update)
        st.caption("변경한 단가는 Supabase 데이터베이스에 바로 저장되며 앱 재배포 후에도 유지됩니다.")

elif menu == "식재료단가 · 푸디스트 기준":
    st.subheader("식재료 단가 · 푸디스트 기준")
    with closing(get_connection()) as conn:
        price_date = price_update_date(conn)
        ingredients = pd.read_sql_query("""
            SELECT item_code AS 상품코드, item_name AS 식재료,
                   supply_price AS 기준단가, total_capacity AS 포장용량, unit AS 단위
            FROM ingredients
            WHERE item_code ~ '^F[0-9]'
            ORDER BY item_name
        """, conn)
        changes = pd.read_sql_query("""
            SELECT update_date AS "변동 일시", item_code AS 상품코드,
                   item_name AS 식재료, old_price AS "기존 단가",
                   new_price AS "새 단가", change_amount AS 변동액
            FROM price_history
            WHERE item_code ~ '^F[0-9]'
            ORDER BY update_date DESC, id DESC
        """, conn)
    if price_date:
        st.caption(f"최근 단가 변경일 · {price_date}")
    with st.container(key="panel-price-search"):
        keyword = st.text_input("식재료명 또는 상품코드 검색", placeholder="식재료명 또는 상품코드 검색",
                                label_visibility="collapsed", key="ingredient_price_search").strip()
    current, history = st.tabs(["현재 단가", "변동 이력"])
    if keyword:
        match = ingredients[["식재료", "상품코드"]].apply(
            lambda column: column.str.contains(keyword, case=False, na=False, regex=False)
        )
        ingredients = ingredients[match.any(axis=1)]
        history_match = changes[["식재료", "상품코드"]].apply(
            lambda column: column.str.contains(keyword, case=False, na=False, regex=False)
        )
        changes = changes[history_match.any(axis=1)]
    current.caption(f"조회 품목 {len(ingredients):,}개")
    history.caption(f"변동 이력 {len(changes):,}건  ·  ▲ 인상  /  ▼ 인하")
    with current.container(key="price-mobile-current"):
        cards = []
        for code, name, price, capacity, unit in ingredients.itertuples(index=False, name=None):
            amount = f"{price:,.0f}원" if pd.notna(price) else "—"
            pack = f"{capacity:g}{unit or ''}" if pd.notna(capacity) else "—"
            cards.append(f'<div class="ht-row"><span>{escape(str(name))}<br><small class="ht-muted">'
                         f'{escape(str(code))} · {escape(pack)}</small></span><b>{amount}</b></div>')
        if cards:
            with st.container(key="panel-current"):
                st.markdown("".join(cards), unsafe_allow_html=True)
        else:
            st.info("검색 결과가 없습니다.")
    current.container(key="price-desktop-current").dataframe(
        ingredients, hide_index=True, width="stretch",
        column_config={
            "기준단가": st.column_config.NumberColumn(format="%d 원"),
            "포장용량": st.column_config.NumberColumn(format="%d"),
        },
    )
    if changes.empty:
        history.info("표시할 단가 변동 이력이 없습니다.")
    else:
        changes["변동액"] = changes["변동액"].map(
            lambda value: f"▲ +{int(value):,}원" if value > 0
            else f"▼ {int(value):,}원" if value < 0 else "—"
        )
        styled = changes.style.apply(
            lambda values: [
                "color: #d32f2f; font-weight: bold" if value.startswith("▲")
                else "color: #1976d2; font-weight: bold" if value.startswith("▼")
                else "" for value in values
            ],
            subset=["변동액"],
        )
        with history.container(key="price-mobile-history"):
            count = len(changes)
            page = st.number_input("이력 페이지", 1, max(1, (count+19)//20), 1, key="history-page") if count > 20 else 1
            cards = []
            for date, code, name, old, new, delta in changes.iloc[(page-1)*20:page*20].itertuples(index=False, name=None):
                color = "#a12a35" if delta.startswith("▲") else "#087a63"
                before = f"{old:,.0f}" if pd.notna(old) else "—"
                after = f"{new:,.0f}" if pd.notna(new) else "—"
                cards.append(f'<div class="ht-row"><span>{escape(str(name))}<br><small class="ht-muted">'
                             f'{escape(str(date))} · {escape(str(code))}</small><br>{before} → {after}원</span>'
                             f'<b style="color:{color}">{escape(delta)}</b></div>')
            with st.container(key="panel-history"):
                st.markdown("".join(cards), unsafe_allow_html=True)
        history.container(key="price-desktop-history").dataframe(
            styled, hide_index=True, width="stretch",
            column_config={
                "기존 단가": st.column_config.NumberColumn(format="%d 원"),
                "새 단가": st.column_config.NumberColumn(format="%d 원"),
            },
        )
