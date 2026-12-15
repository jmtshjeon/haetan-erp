import json
from copy import deepcopy
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parent
RECIPE_FOLDER = ROOT / "레시피"
MENU_PHOTO_NAMES = {
    "관자튀김 8개": "관자튀김",
    "관자추가 8개": "관자추가",
    "미나리추가 100g": "미나리추가",
    "꽃삼겹 오징어굴보쌈": "오징어무침 통영굴보쌈한상",
    "알배기 굴초무침": "알배기통영굴무침",
    "통영 생굴 단품": "통영생굴",
    "갓성비 세트": "갓성비세트",
}
APPETIZER_MENUS = {
    "미나리백합탕", "오징어초무침", "오징어해장탕", "오징어묵은지전",
    "골뱅이비빔칼국수", "오징어숙회", "아바이오징어순대SET",
}
MENU_BOARD_ORDER = ("메인메뉴", "안주류", "점심특선", "추가 메뉴", "사이드", "하이볼", "프랩")


def menu_board_category(category, name):
    if "하이볼" in name:
        return "하이볼"
    if category == "주류/음료":
        return None
    if category in ("최종메뉴", "메인메뉴", "신메뉴", "세트메뉴"):
        if name == "날치알볶음밥":
            return "추가 메뉴"
        return "안주류" if name in APPETIZER_MENUS else "메인메뉴"
    if category == "추가메뉴":
        return "사이드" if name == "오징어만두튀김" else "추가 메뉴"
    return category


def recipe_display_category(file):
    category = file.parent.parent.name
    name = file.parent.name.replace("／", "/")
    return menu_board_category(category, name)


def find_photo(folder, stem):
    for extension in (".jpg", ".jpeg", ".png", ".webp"):
        photo = folder / f"{stem}{extension}"
        if photo.is_file():
            return photo
    return None


def find_menu_photo(menu):
    folder = ROOT / "메뉴이미지"
    return find_photo(folder, menu) or find_photo(folder, MENU_PHOTO_NAMES.get(menu, menu))


def save_recipe(path, recipe, photos, original):
    if path.read_bytes() != original:
        raise ValueError("다른 변경이 저장되었습니다. 편집을 닫고 다시 열어 주세요.")
    for name, data in photos.items():
        (path.parent / name).write_bytes(data)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        updated_on = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
        json.dump({**recipe, "updated_on": updated_on}, handle, ensure_ascii=False, indent=2)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def photo_note(step, position):
    notes = step.get("photo_notes", [])
    if position <= len(notes):
        return notes[position - 1]
    return {key: step[key] for key in ("description", "caution") if key in step} if position == 1 else {}


def edit_recipe(st, path, recipe, rows, original):
    key = f"recipe-draft:{path}"
    if not st.checkbox("레시피 수정", key=f"{key}:open"):
        st.session_state.pop(key, None)
        return recipe, {}

    # Keep the form widget ID separate from the unsaved recipe draft.
    with st.form(f"{key}:form"):
        updated = deepcopy(recipe)
        photos = {}
        updated["servings"] = st.text_input("기준 분량", recipe["servings"]).strip()
        preparation = st.text_area("조리 전 준비 (한 줄에 한 항목)", "\n".join(recipe.get("preparation", [])))
        updated["preparation"] = [line.strip() for line in preparation.splitlines() if line.strip()]
        with st.expander("재료 표시 이름"):
            labels = updated.setdefault("ingredient_labels", {})
            for name in dict.fromkeys(row[0].strip() for row in rows):
                labels[name] = st.text_input(name, labels.get(name, name), key=f"{key}:label:{name}").strip() or name
        for index, step in enumerate(updated["steps"], start=1):
            with st.expander(f"{index}. {step['title']}", expanded=True):
                notes = []
                for position in range(1, 4):
                    field = f"{key}:{index}:{position}"
                    note = dict(photo_note(step, position))
                    st.markdown(f"**사진 {position}**")
                    note["title"] = st.text_input("제목", note.get("title", ""), key=f"{field}:title")
                    note["description"] = st.text_area("조리 설명", note.get("description", ""), key=f"{field}:body")
                    note["caution"] = st.text_input("주의사항", note.get("caution", ""), key=f"{field}:caution")
                    upload = st.file_uploader("사진 추가 또는 교체", type=["jpg", "jpeg", "png", "webp"], key=f"{field}:photo")
                    if upload:
                        data = upload.getvalue()
                        name = f"{index:02}-{position}-{sha256(data).hexdigest()}{Path(upload.name).suffix.lower()}"
                        photos[name] = data
                        note["photo"] = name
                    notes.append(note)
                step["photo_notes"] = notes
        updated["serving_method"] = st.text_area("제공법", recipe.get("serving_method", ""))
        updated["serving_caution"] = st.text_input("제공 시 주의사항", recipe.get("serving_caution", ""))
        if st.form_submit_button("미리보기"):
            if updated["servings"]:
                base = st.session_state.get(key, (None, None, original))[2]
                st.session_state[key] = updated, photos, base
            else:
                st.session_state.pop(key, None)
                st.error("기준 분량을 입력해 주세요.")

    if key not in st.session_state:
        return recipe, {}
    draft, photos, base = st.session_state[key]
    if st.button("미리본 내용 저장", key=f"{key}:save"):
        try:
            save_recipe(path, draft, photos, base)
        except (OSError, ValueError) as error:
            st.error(f"저장하지 못했습니다. {error}")
        else:
            del st.session_state[key]
            st.success("레시피를 저장했습니다.")
            return draft, {}
    st.info("미리보기 · 아래 내용을 확인한 뒤 저장해 주세요.")
    return draft, photos


def show_recipes(st, get_connection, is_admin=False):
    st.markdown("""
    <style>
    .recipe-table{width:100%;table-layout:fixed;border-collapse:collapse;color:#232832;font-size:.94rem}
    .recipe-table caption{caption-side:top;text-align:left;font-weight:700;padding:6px 0 10px}
    .recipe-table th,.recipe-table td{padding:9px 12px!important;border:none!important;border-bottom:1px solid #e9edf3!important;overflow-wrap:anywhere}
    .recipe-table th{background:#f5f6f8;text-align:left;color:#58647d}
    .recipe-table :is(td,th):last-child{text-align:right;width:35%;font-weight:700;color:#293680}
    .st-key-recipe-cover{background:#f5f6f8;padding:14px;border-radius:16px}
    .st-key-recipe-cover [data-testid="stElementContainer"],.st-key-recipe-cover [data-testid="stImage"]{margin:auto;max-width:250px}
    .st-key-recipe-heading [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;align-items:center}
    .st-key-recipe-heading [data-testid="stColumn"]{min-width:0!important}
    .st-key-recipe-heading [data-testid="stColumn"]:last-child{flex:0 0 auto!important;width:auto!important}
    .st-key-recipe-heading button p{white-space:nowrap;font-size:.88rem}
    .ht-number{background:#eef0fa;color:#293680;border-radius:9px;display:inline-block;padding:5px 11px;font-weight:750;margin-right:10px}
    .ht-guide{color:#232832;word-break:keep-all;overflow-wrap:anywhere;line-height:1.7}
    .ht-guide .ht-title{margin:22px 0 12px}
    .ht-guide .ht-title:first-child{margin-top:0}
    .ht-guide ol{padding:0;margin:0;list-style:none}
    .ht-guide li{display:flex;align-items:flex-start;margin:0;padding:14px 0;border-bottom:1px solid #e5e9f0}
    .ht-guide .ht-number{min-width:34px;flex:none;text-align:center;padding:4px 8px;margin-right:13px}
    .ht-guide .ht-action{flex:1;min-width:0}
    .ht-guide .ht-action b{display:block;margin:2px 0 4px}
    .ht-guide strong{color:#293680;font-weight:750}
    .ht-guide .ht-line+.ht-line{margin-top:5px}
    .ht-guide .ht-warn,.ht-guide .ht-pending{padding:13px 16px;margin-top:14px;border-radius:12px}
    .ht-guide .ht-warn{color:#982537;background:#fff2f1}
    .ht-guide .ht-pending{color:#774911;background:#fff7e8}
    .ht-guide .ht-warn strong,.ht-guide .ht-pending strong{color:inherit}
    .ht-guide .ht-warn b,.ht-guide .ht-pending b{display:block;margin-bottom:3px}
    @media(max-width:767px){
    .st-key-recipe-layout [data-testid="stHorizontalBlock"]{flex-direction:column-reverse!important;flex-wrap:nowrap!important}
    .st-key-recipe-layout [data-testid="stColumn"]{width:100%!important;flex:auto!important;min-width:0!important}
    .st-key-recipe-heading button{padding:.4rem!important}
    .st-key-recipe-heading button p{font-size:.77rem}
    }
    </style>""", unsafe_allow_html=True)
    with st.container(key="recipe-page"):
        render_recipe_page(st, get_connection, is_admin)


def render_recipe_page(st, get_connection, is_admin):
    st.subheader("조리 매뉴얼")
    files = sorted(file for file in RECIPE_FOLDER.glob("*/*/레시피.json") if recipe_display_category(file))
    if not files:
        st.info("등록된 레시피가 없습니다.")
        return
    update_dates = ["2026-11-16"]
    for file in files:
        try:
            updated_on = json.loads(file.read_text(encoding="utf-8-sig")).get("updated_on")
            if updated_on:
                update_dates.append(updated_on)
        except (OSError, UnicodeError, ValueError):
            continue
    st.caption(f"업데이트 날짜 · {max(update_dates)}")

    groups = {recipe_display_category(file) for file in files}
    ordered = [group for group in MENU_BOARD_ORDER if group in groups]
    ordered.extend(sorted(groups.difference(MENU_BOARD_ORDER)))
    requested = st.session_state.pop("home_selection", None)
    if requested:
        st.session_state.pop("recipe-search", None)
        st.session_state.pop("recipe-category", None)
        st.session_state.pop("recipe-selected", None)
    with st.container(key="panel-recipe-filter"):
        term = st.text_input("메뉴명 검색", placeholder="메뉴명 검색", key="recipe-search",
                             label_visibility="collapsed").strip().casefold()
        category = st.pills("메뉴 분류", ["전체", *ordered], default="전체", key="recipe-category",
                            label_visibility="collapsed") or "전체"
        matches = [file for file in files if (category == "전체" or recipe_display_category(file) == category)
                   and term in file.parent.name.replace("／", "/").casefold()]
        if not matches:
            st.info("검색 결과가 없습니다. 검색어나 분류를 변경하세요.")
            return
        default = next((i for i, file in enumerate(matches) if str(file) == requested), None)
        if default is None:
            default = next((i for i, file in enumerate(matches) if file.parent.name == "돌판오징어2인"), 0)
        selected = st.selectbox("메뉴 선택", matches, index=default,
                                format_func=lambda file: file.parent.name.replace("／", "/"),
                                key="recipe-selected")
    with st.container(key="panel-recipe"):
        render_selected_recipe(st, get_connection, is_admin, selected)


def render_selected_recipe(st, get_connection, is_admin, selected):
    recipe_file = selected
    category = selected.parent.parent.name
    menu = selected.parent.name.replace("／", "/")
    try:
        original = recipe_file.read_bytes()
        recipe = json.loads(original.decode("utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        st.error("레시피 파일을 읽을 수 없습니다.")
        return

    with closing(get_connection()) as conn:
        rows = conn.execute(
            """SELECT bom.ingredient_name, bom.input_qty,
                      (SELECT unit FROM ingredients
                       WHERE TRIM(item_name) = TRIM(bom.ingredient_name) LIMIT 1)
               FROM menu_bom AS bom
               WHERE TRIM(menu_name) = ? AND menu_type = ?
               ORDER BY bom.id""",
            (menu, category),
        ).fetchall()
        prep_batches = required_prep_batches(conn, menu, rows) if category != "프랩" else {}
        prep_yield = None
        if category == "프랩":
            stored = conn.execute(
                """SELECT sell_price_or_weight FROM menu_bom
                   WHERE TRIM(menu_name) = ? AND menu_type = '프랩'
                   ORDER BY id LIMIT 1""",
                (menu,),
            ).fetchone()
            prep_yield = stored[0] if stored else None

    photos = {}
    if is_admin:
        recipe, photos = edit_recipe(st, recipe_file, recipe, rows, original)
    basis = prep_yield_text(prep_yield) if category == "프랩" else recipe["servings"]
    cover = find_menu_photo(menu)
    groups = recipe_ingredient_groups(recipe, rows, category)
    sections = [("meta", basis)]
    for heading, group in groups:
        sections.extend((("heading", heading), ("table", [("재료", "투입량"), *group])))
    if not groups:
        sections.append(("text", "원가 데이터에 등록된 재료가 없습니다."))
    sections.extend(recipe_instruction_sections(recipe_file, recipe, photos))
    if prep_batches:
        sections.extend((("heading", "참고 · 필요한 프랩"),
                         ("text", " · ".join(prep_batches)),
                         ("text", "제조량과 제조법은 앱의 ‘필요한 프랩’에서 별도 PDF로 확인하세요.")))
    document_name = "프랩 제조 매뉴얼" if category == "프랩" else "조리 매뉴얼"
    with st.container(key="recipe-heading"):
        title, action = st.columns([3, 1], vertical_alignment="center")
        title.markdown(f'<h3 style="margin:0;padding:0">{escape(menu)}</h3>'
                       f'<span class="ht-muted">{escape(basis)}</span>', unsafe_allow_html=True)
        with action:
            recipe_pdf_download(st, menu, sections, document_name, f"{category}/{menu}", cover)
    with st.container(key="recipe-layout"):
        ingredients, cover_column = st.columns([3, 2], gap="medium") if cover else (st.container(), None)
    if cover:
        with cover_column:
            st.markdown('<div class="ht-title">완성 사진</div>', unsafe_allow_html=True)
            with st.container(key="recipe-cover"):
                st.image(str(cover), width=250)
    with ingredients:
        st.markdown('<div class="ht-title">식재료 및 투입량</div>', unsafe_allow_html=True)
        if rows:
            for heading, group in groups:
                table_rows = [f"<tr><td>{escape(label)}</td><td>{escape(amount)}</td></tr>"
                              for label, amount in group]
                st.markdown(
                    f'<table class="recipe-table"><caption>{heading}</caption><thead><tr>'
                    '<th scope="col">재료</th><th scope="col">투입량</th></tr></thead><tbody>'
                    + "".join(table_rows) + "</tbody></table>",
                    unsafe_allow_html=True,
                )
        else:
            st.info("원가 데이터에 등록된 재료가 없습니다.")

    if prep_batches:
        st.markdown("#### 필요한 프랩")
        st.caption("위 재료표는 이 메뉴의 사용량이고, 아래 프랩 재료는 한 번 만드는 분량입니다.")
        for prep_name, (yield_weight, prep_rows) in prep_batches.items():
            with st.expander(prep_name):
                render_prep_batch(st, prep_name, yield_weight, prep_rows, f"{category}/{menu}", is_admin=is_admin)

    st.divider()
    render_recipe_instructions(st, recipe_file, recipe, is_admin=is_admin)


def recipe_ingredient_groups(recipe, rows, category):
    labels = recipe.get("ingredient_labels", {})
    toppings = set(recipe.get("toppings", []))
    ingredients, garnishes = [], []
    for name, quantity, unit in rows:
        group = garnishes if name.strip() in toppings else ingredients
        group.append((labels.get(name.strip(), name), f"{quantity:g} {unit or ''}".strip()))
    ingredient_heading = "1회 제조 재료" if category == "프랩" else "조리 재료"
    return [(heading, group) for heading, group in
            ((ingredient_heading, ingredients), ("제공 전 토핑", garnishes)) if group]


def recipe_pdf_download(st, name, sections, document_name, key, cover=None):
    try:
        from recipe_pdf import build_recipe_pdf
    except ImportError:
        st.caption("PDF 생성 도구를 불러오지 못했습니다.")
        return
    safe_name = name.translate(str.maketrans('/\\:*?"<>|', '／＼：＊？＂＜＞｜'))
    st.download_button(
        "PDF 다운로드" if key and ":prep:" not in key else f"{document_name} PDF 다운로드",
        data=lambda: build_recipe_pdf(name, sections, document_name, cover),
        file_name=f"{safe_name}_{document_name.replace(' ', '')}.pdf",
        mime="application/pdf",
        key=f"recipe-pdf:{key}",
        on_click="ignore",
    )


def required_prep_batches(conn, menu, rows):
    if not rows:
        return {}
    linked = conn.execute(
        """WITH RECURSIVE dependencies(name) AS (
               SELECT TRIM(ingredient_name) FROM menu_bom WHERE TRIM(menu_name) = ?
               UNION
               SELECT TRIM(bom.ingredient_name) FROM menu_bom AS bom
               JOIN dependencies ON TRIM(bom.menu_name) = dependencies.name
           )
           SELECT TRIM(bom.menu_name), bom.sell_price_or_weight, bom.ingredient_name, bom.input_qty,
                  COALESCE(
                      (SELECT unit FROM ingredients WHERE TRIM(item_name) = TRIM(bom.ingredient_name) LIMIT 1),
                      CASE WHEN EXISTS (
                          SELECT 1 FROM menu_bom AS prep
                          WHERE prep.menu_type = '프랩' AND TRIM(prep.menu_name) = TRIM(bom.ingredient_name)
                      ) THEN 'g' END
                  )
           FROM menu_bom AS bom
           JOIN dependencies ON TRIM(bom.menu_name) = dependencies.name
           WHERE bom.menu_type = '프랩' AND TRIM(bom.menu_name) <> ?
           ORDER BY bom.id""",
        (menu, menu),
    )
    batches = {}
    for name, weight, ingredient, quantity, unit in linked:
        batches.setdefault(name, (weight, []))[1].append((ingredient, quantity, unit))
    direct = dict.fromkeys(name.strip() for name, _, _ in rows)
    return {name: batches[name] for name in dict.fromkeys([*direct, *batches]) if name in batches}


def prep_yield_text(weight):
    if weight is None or weight <= 0:
        return "1회 제조 기준 · 총 생산량 미등록"
    kilograms = f" ({weight / 1000:,.3f}".rstrip("0").rstrip(".") + " kg)" if weight >= 1000 else ""
    return f"1회 제조 기준 · 총 생산량 {weight:,.3f}".rstrip("0").rstrip(".") + f" g{kilograms}"


def load_prep_recipe(name):
    recipe_file = RECIPE_FOLDER / "프랩" / name.replace("/", "／") / "레시피.json"
    try:
        recipe = json.loads(recipe_file.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        recipe = None
    return recipe_file, recipe


def render_prep_batch(st, name, weight, rows, menu_key, *, is_admin=False):
    recipe_file, recipe = load_prep_recipe(name)
    basis = prep_yield_text(weight)
    st.caption(basis)
    labels = (recipe or {}).get("ingredient_labels", {})
    ingredients = [
        {"재료": labels.get(ingredient.strip(), ingredient), "배치 투입량": f"{quantity:g} {unit or ''}".strip()}
        for ingredient, quantity, unit in rows
    ]
    st.table(ingredients)
    sections = [("meta", basis), ("heading", "1회 제조 재료"),
                ("table", [("재료", "배치 투입량"), *(tuple(row.values()) for row in ingredients)])]
    if recipe:
        sections.extend(recipe_instruction_sections(recipe_file, recipe, {}))
    else:
        sections.append(("text", "프랩 제조법 확인이 필요합니다."))
    recipe_pdf_download(st, name, sections, "프랩 제조 매뉴얼", f"{menu_key}:prep:{name}")
    if not recipe:
        st.caption("프랩 제조법 확인이 필요합니다.")
        return
    render_recipe_instructions(st, recipe_file, recipe, is_admin=is_admin)


def step_photo(folder, note, photos, index, position):
    name = note.get("photo")
    photo = photos.get(name)
    if photo is not None:
        return photo
    if name and Path(name).name == name and (folder / name).is_file():
        return folder / name
    photo = find_photo(folder, f"{index:02}-{position}")
    return photo or (find_photo(folder, f"{index:02}") if position == 1 else None)


def recipe_instruction_sections(recipe_file, recipe, photos):
    if recipe.get("review_note"):
        yield "text", recipe["review_note"]
    if recipe.get("preparation"):
        yield "heading", "조리 전 준비"
        for number, item in enumerate(recipe["preparation"], start=1):
            yield "text", f"{number}. {item}"
    yield "heading", "조리"
    for index, step in enumerate(recipe["steps"], start=1):
        yield "step", f"{index}. {step['title']}"
        for position in range(1, 4):
            note = photo_note(step, position)
            photo = step_photo(recipe_file.parent, note, photos, index, position)
            if photo:
                yield "image", photo
            yield "text", note.get("title")
            yield "text", note.get("description")
            if note.get("caution"):
                yield "warning", f"주의사항 · {note['caution']}"
    yield "heading", "제공법"
    yield "text", recipe.get("serving_method") or "제공 방법 추가 예정"
    if recipe.get("serving_caution"):
        yield "warning", f"주의사항 · {recipe['serving_caution']}"



def _source_id(recipe):
    """Guard approved copy against changes to the underlying instructions."""
    content = {k: recipe.get(k) for k in (
        "servings", "preparation", "steps", "serving_method", "serving_caution", "review_note"
    )}
    encoded = json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return sha256(encoded).hexdigest()


# Display text only. Original files, edit forms and PDF input retain their source values.
_DISPLAY_GUIDES = {
    '점심특선/1인삼겹수육(점심)': {
        "source": '2075aac75106279713ed9376cea5d03dfeb1947a88f3590fcdd628ab30bcd9f8',
        "review": '점심 기준을 일반 메뉴에서 가져오지 않습니다. PDF에 1인 수육 수량만 기재되어 있습니다. 1인 메뉴의 써는 방식, 담음새와 곁들임을 확인하세요. 꽃삼겹수육 조리문은 복사하지 않습니다.',
        "reference": 'PDF 32쪽 / 조리메뉴얼 A194:E225',
    },
    '점심특선/돌판오제2인(점심)': {
        "source": 'ba4fd85cd59bfe06616a8cc1efa85bd7fb74c912fd7b185494c02a6e5b24b0da',
        "steps": (
            ('주재료 볶기', '달군 웍에 식용유를 두르세요. 손질한 오징어와 제육을 넣고 **약 20초** 볶으세요.'),
            ('채소와 양념 넣기', '양파, 대파와 고춧가루 두 종류를 넣고 **10초** 볶으세요.'),
            ('소스로 마무리하기', '볶음소스와 참기름을 넣고 **10초** 더 볶으세요.'),
        ),
        "preparation": ('웍과 돌판을 달구고 나무 받침과 돌판 집게를 준비하세요.',),
        "serving": '달군 돌판에 볶음을 옮겨 나무 받침에 올리고, 부추와 볶음참깨를 얹으세요.',
        "review": '점심 기준을 일반 메뉴에서 가져오지 않습니다. 엑셀 재료표의 식용유 90g과 PDF·엑셀 조리문의 2oz는 단위가 다릅니다. 앱 재료표에서 계량하고 일반·점심 수량을 섞지 않습니다.',
        "reference": 'PDF 31쪽 / 조리메뉴얼 A153:E184',
    },
    '점심특선/돌판오징어2인(점심)': {
        "source": 'aa150be0511e63aba64823eecc2c9850e2c5ce8ed70cebdcd0248098e6b81be4',
        "steps": (
            ('오징어 볶기', '달군 웍에 식용유 **60g**을 두르세요. 손질한 오징어 **300g**을 넣고 **약 20초** 볶으세요.'),
            ('채소와 고춧가루 넣기', '같은 웍에 양파 **200g**, 대파 **150g**, 굵은 고춧가루 **10g**, 매운 고춧가루 **5g**을 넣으세요. **10초** 볶으세요.'),
            ('소스로 마무리하기', '볶음소스 **120g**과 참기름 **10g**을 넣고 **10초** 더 볶으세요.'),
        ),
        "preparation": ('웍을 미리 달구세요.', '제공할 돌판을 미리 달구고 나무 받침과 돌판 집게를 준비하세요.'),
        "serving": '달군 돌판에 볶음을 옮겨 담고 나무 받침에 올리세요.\n부추 **10g**과 볶음참깨 **10g**을 얹어 내세요.',
        "review": '점심 기준을 일반 메뉴에서 가져오지 않습니다. PDF와 엑셀 조리문에는 식용유 2oz, 소스 4oz로 적혀 있습니다. 엑셀 재료표와 앱은 각각 60g, 120g입니다. 단위를 환산하지 않고 앱 표기를 사용합니다. PDF의 대체 고명은 넣지 않습니다.',
        "reference": 'PDF 28쪽 / 조리메뉴얼 A30:E61',
    },
    '점심특선/돌판제육2인(점심)': {
        "source": 'ce8b4bb6597a3ae9475481b92454606986dc7c8df1a36491bb131d6d43955a8b',
        "steps": (
            ('주재료 볶기', '달군 웍에 식용유를 두르세요. 손질한 제육을 넣고 **약 20초** 볶으세요.'),
            ('채소와 양념 넣기', '양파, 대파와 고춧가루 두 종류를 넣고 **10초** 볶으세요.'),
            ('소스로 마무리하기', '볶음소스와 참기름을 넣고 **10초** 더 볶으세요.'),
        ),
        "preparation": ('웍과 돌판을 달구고 나무 받침과 돌판 집게를 준비하세요.',),
        "serving": '달군 돌판에 볶음을 옮겨 나무 받침에 올리고, 부추와 볶음참깨를 얹으세요.',
        "review": '점심 기준을 일반 메뉴에서 가져오지 않습니다. PDF와 엑셀 조리문의 oz 표기를 앱 재료표에 옮기지 않습니다. 고명은 앱에 있는 부추와 볶음참깨만 사용합니다.',
        "reference": 'PDF 29쪽 / 조리메뉴얼 A112:E143',
    },
    '점심특선/백합칼국수(점심)': {
        "source": '87a09e821757ddc348b3b43b30df396e94f0fc20cd5a7af8287b5e8356c22f0c',
        "steps": (
            ('백합 담기', '냉동 백합을 씻어 냄비에 담으세요.'),
            ('면과 육수 넣기', '백합 위에 칼국수 면을 올린 뒤 재료표의 육수를 부으세요.'),
            ('고명 올리기', '미나리와 고추를 올리세요.'),
        ),
        "review": '점심 기준을 일반 메뉴에서 가져오지 않습니다. 참고자료에 있는 쑥갓이나 냉동 면 규격은 추가하지 않습니다. 가열 위치, 시간, 익힘 확인 방법과 제공 시점을 확인해 주세요.',
        "reference": 'PDF 35쪽 / 조리메뉴얼 F71:J102',
    },
    '점심특선/불치즈돌판오징어2인(점심)': {
        "source": '346670ce7c30de084bbf0957fde47a48541ed5423b6336b867b454e4fee41d80',
        "steps": (
            ('주재료 볶기', '달군 웍에 식용유를 두르세요. 손질한 오징어를 넣고 **약 20초** 볶으세요.'),
            ('채소와 양념 넣기', '양파, 대파와 고춧가루 두 종류를 넣고 **10초** 볶으세요.'),
            ('소스로 마무리하기', '볶음소스와 참기름을 넣고 **10초** 더 볶으세요.'),
        ),
        "preparation": ('웍과 돌판을 달구고 나무 받침과 돌판 집게를 준비하세요.',),
        "serving": '달군 돌판에 볶음을 옮겨 나무 받침에 올리고, 부추와 볶음참깨를 얹으세요. 피자치즈와 눈꽃치즈를 각각 담아 함께 내세요.',
        "review": '점심 기준을 일반 메뉴에서 가져오지 않습니다. 엑셀의 치즈돌판오징어 재료표에 문어·샐러드 재료가 섞여 있습니다. 이 표는 제외합니다. 고춧가루와 치즈 중량은 해당 메뉴의 앱 재료표를 따릅니다.',
        "reference": 'PDF 30쪽 / 조리메뉴얼 A71:E102',
    },
    '점심특선/오징어해장탕(점심)': {
        "source": 'c21714a4d2344e71ed3415cebca0cb7274755acfd76ff05181a4adfa81fc4f36',
        "steps": (
            ('냄비에 담기', '무채, 콩나물, 손질한 오징어를 냄비에 담으세요.'),
            ('양념과 채소 올리기', '고춧가루와 채소를 올리세요.'),
            ('육수 붓기', '연포탕 육수를 부으세요.'),
        ),
        "serving": '계란과 김가루를 곁들이는 방법은 판매 품목에 맞게 확인해 주세요.',
        "review": 'PDF는 안주용, 엑셀 신메뉴는 1인분입니다. 계란·김가루를 내는 방식과 가열 방법을 구분해서 확인하세요. 자료의 ‘곱슬이’를 임의로 다른 이름으로 대체하지 않습니다.',
        "reference": 'PDF 40쪽 / 조리메뉴얼 K71:O102 / 신메뉴 U234:Y260',
    },
    '최종메뉴/1인삼겹수육': {
        "source": '2075aac75106279713ed9376cea5d03dfeb1947a88f3590fcdd628ab30bcd9f8',
        "review": 'PDF에 1인 수육 수량만 기재되어 있습니다. 1인 메뉴의 써는 방식, 담음새와 곁들임을 확인하세요. 꽃삼겹수육 조리문은 복사하지 않습니다.',
        "reference": 'PDF 32쪽 / 조리메뉴얼 A194:E225',
    },
    '최종메뉴/골뱅이비빔칼국수': {
        "source": 'fcc55528f23e4d12f76e54e21a94f0704cdb6234833e2bd2728cccefffcfde54',
        "steps": (
            ('면 삶기', '끓는 물에 칼국수 면을 넣고 **3분** 삶으세요. 찬물에 헹구세요.'),
            ('무침 만들기', '골뱅이와 채소에 초무침소스와 고춧가루를 넣고 버무리세요.'),
            ('접시에 담기', '무침을 접시에 둥글게 담고 가운데에 면을 놓으세요.'),
        ),
        "serving": '면에 참기름과 볶음참깨를 곁들여 내세요.',
        "review": '참고자료는 골뱅이 국물과 오징어채도 언급합니다. 앱 조리문에 없는 항목은 현행 식재료표와 대조하기 전까지 추가하지 않습니다.',
        "reference": 'PDF 36쪽 / 조리메뉴얼 F112:J143',
    },
    '최종메뉴/까망먹물카츠': {
        "source": '356295ad83de644b51939dd5cd008c3c0864cd2400684e6657ea842d2f80d328',
        "review": '제품 상태, 조리 장비, 온도·시간, 소스와 담음새를 확인하세요.',
        "reference": '',
    },
    '최종메뉴/꽃삼겹수육(대).오징어무침': {
        "source": 'f12b99841bdc038c6ee8ea170de6afcbaec0517552cb0f8ef57bcfe7d2d60c92',
        "steps": (
            ('분량 맞추기', '선택한 크기의 재료표에 맞춰 수육을 계량하세요.'),
            ('수육 썰기', '수육을 **약 2mm** 두께로 썰어 주세요.'),
            ('접시에 담기', '수육을 둥글게 둘러 담고 가운데에 부추를 올리세요.'),
        ),
        "serving": '재료표에 있는 오징어무침과 곁들임을 함께 내세요.',
        "review": '소·중·대의 수육량과 곁들임은 각각의 재료표를 따릅니다. 참고자료의 한 가지 분량을 다른 크기에 공통 적용하지 않습니다.',
        "reference": 'PDF 32쪽 / 조리메뉴얼 A194:E225',
    },
    '최종메뉴/꽃삼겹수육(소).오징어무침': {
        "source": 'f12b99841bdc038c6ee8ea170de6afcbaec0517552cb0f8ef57bcfe7d2d60c92',
        "steps": (
            ('분량 맞추기', '선택한 크기의 재료표에 맞춰 수육을 계량하세요.'),
            ('수육 썰기', '수육을 **약 2mm** 두께로 썰어 주세요.'),
            ('접시에 담기', '수육을 둥글게 둘러 담고 가운데에 부추를 올리세요.'),
        ),
        "serving": '재료표에 있는 오징어무침과 곁들임을 함께 내세요.',
        "review": '소·중·대의 수육량과 곁들임은 각각의 재료표를 따릅니다. 참고자료의 한 가지 분량을 다른 크기에 공통 적용하지 않습니다.',
        "reference": 'PDF 32쪽 / 조리메뉴얼 A194:E225',
    },
    '최종메뉴/꽃삼겹수육(중).오징어무침': {
        "source": 'f12b99841bdc038c6ee8ea170de6afcbaec0517552cb0f8ef57bcfe7d2d60c92',
        "steps": (
            ('분량 맞추기', '선택한 크기의 재료표에 맞춰 수육을 계량하세요.'),
            ('수육 썰기', '수육을 **약 2mm** 두께로 썰어 주세요.'),
            ('접시에 담기', '수육을 둥글게 둘러 담고 가운데에 부추를 올리세요.'),
        ),
        "serving": '재료표에 있는 오징어무침과 곁들임을 함께 내세요.',
        "review": '소·중·대의 수육량과 곁들임은 각각의 재료표를 따릅니다. 참고자료의 한 가지 분량을 다른 크기에 공통 적용하지 않습니다.',
        "reference": 'PDF 32쪽 / 조리메뉴얼 A194:E225',
    },
    '최종메뉴/날치알볶음밥': {
        "source": '81f5c80406f3a70b3bffc1018640659683587e0c93c29887bf5d72f6e0bbb7c1',
        "steps": (
            ('밥 담기', '따뜻한 밥을 그릇에 담고 참기름을 두르세요.'),
            ('김가루 두르기', '그릇 가장자리에 김가루를 둥글게 두르세요.'),
            ('채소 담기', '가운데에 부추와 당근을 담으세요.'),
        ),
        "serving": '날치알을 위에 올려 내세요.',
        "review": 'PDF에 날치알 10g과 1스푼이 함께 표기됩니다. 스푼을 중량으로 환산하지 않습니다. 앱에 없는 별도 볶기 과정도 추가하지 않습니다.',
        "reference": 'PDF 39쪽 / 조리메뉴얼 K30:O61',
    },
    '최종메뉴/돌판오제2인': {
        "source": '764a66be6aa1294507033a98ee29ef7f6767098c106b1859c7eed7778847d55d',
        "steps": (
            ('주재료 볶기', '달군 웍에 식용유를 두르세요. 손질한 오징어와 제육을 넣고 **약 20초** 볶으세요.'),
            ('채소와 양념 넣기', '양파, 대파와 고춧가루 두 종류를 넣고 **10초** 볶으세요.'),
            ('소스로 마무리하기', '볶음소스와 참기름을 넣고 **10초** 더 볶으세요.'),
        ),
        "preparation": ('웍과 돌판을 달구고 나무 받침과 돌판 집게를 준비하세요.',),
        "serving": '달군 돌판에 볶음을 옮겨 나무 받침에 올리고, 부추와 볶음참깨를 얹으세요.',
        "review": '엑셀 재료표의 식용유 90g과 PDF·엑셀 조리문의 2oz는 단위가 다릅니다. 앱 재료표에서 계량하고 일반·점심 수량을 섞지 않습니다.',
        "reference": 'PDF 31쪽 / 조리메뉴얼 A153:E184',
    },
    '최종메뉴/돌판오징어2인': {
        "source": 'e539b2e56ec2893ba0386c58af3cf37c987c07dfc6aed03a9db17c19e96ab7c2',
        "steps": (
            ('오징어 볶기', '달군 웍에 식용유 **60g**을 두르세요. 손질한 오징어 **300g**을 넣고 **약 20초** 볶으세요.'),
            ('채소와 고춧가루 넣기', '같은 웍에 양파 **200g**, 대파 **150g**, 굵은 고춧가루 **10g**, 매운 고춧가루 **5g**을 넣으세요. **10초** 볶으세요.'),
            ('소스로 마무리하기', '볶음소스 **120g**과 참기름 **10g**을 넣고 **10초** 더 볶으세요.'),
        ),
        "preparation": ('웍을 미리 달구세요.', '제공할 돌판을 미리 달구고 나무 받침과 돌판 집게를 준비하세요.'),
        "serving": '달군 돌판에 볶음을 옮겨 담고 나무 받침에 올리세요.\n부추 **10g**과 볶음참깨 **10g**을 얹어 내세요.',
        "review": 'PDF와 엑셀 조리문에는 식용유 2oz, 소스 4oz로 적혀 있습니다. 엑셀 재료표와 앱은 각각 60g, 120g입니다. 단위를 환산하지 않고 앱 표기를 사용합니다. PDF의 대체 고명은 넣지 않습니다.',
        "reference": 'PDF 28쪽 / 조리메뉴얼 A30:E61',
    },
    '최종메뉴/돌판제육2인': {
        "source": '0247d8b2c443e637decdf8cc7b7d0c65f16ce90d30ae3fcc6867d7698221837c',
        "steps": (
            ('주재료 볶기', '달군 웍에 식용유를 두르세요. 손질한 제육을 넣고 **약 20초** 볶으세요.'),
            ('채소와 양념 넣기', '양파, 대파와 고춧가루 두 종류를 넣고 **10초** 볶으세요.'),
            ('소스로 마무리하기', '볶음소스와 참기름을 넣고 **10초** 더 볶으세요.'),
        ),
        "preparation": ('웍과 돌판을 달구고 나무 받침과 돌판 집게를 준비하세요.',),
        "serving": '달군 돌판에 볶음을 옮겨 나무 받침에 올리고, 부추와 볶음참깨를 얹으세요.',
        "review": 'PDF와 엑셀 조리문의 oz 표기를 앱 재료표에 옮기지 않습니다. 고명은 앱에 있는 부추와 볶음참깨만 사용합니다.',
        "reference": 'PDF 29쪽 / 조리메뉴얼 A112:E143',
    },
    '최종메뉴/미나리백합탕': {
        "source": '2993928ff411e2eac3989888d7468be3a65c09e96eb37184f635a392616ee9bc',
        "steps": (
            ('백합 담기', '냉동 백합을 씻어 냄비에 담으세요.'),
            ('육수 넣기', '육수와 청양고추를 넣으세요.'),
            ('고명 올리기', '미나리와 고명을 올리세요.'),
        ),
        "review": '참고자료의 백합탕에는 쑥갓도 언급됩니다. 앱의 미나리를 유지하고, 끓이는 장소와 익힘·제공 기준을 확인하세요.',
        "reference": 'PDF 41쪽 / 조리메뉴얼 K112:O143',
    },
    '최종메뉴/불치즈돌판오징어2인': {
        "source": '3c7a34c10d1a4fd7b2d5a68030a8fb2780507c30d9fee20563753d31862232a2',
        "steps": (
            ('주재료 볶기', '달군 웍에 식용유를 두르세요. 손질한 오징어를 넣고 **약 20초** 볶으세요.'),
            ('채소와 양념 넣기', '양파, 대파와 고춧가루 두 종류를 넣고 **10초** 볶으세요.'),
            ('소스로 마무리하기', '볶음소스와 참기름을 넣고 **10초** 더 볶으세요.'),
        ),
        "preparation": ('웍과 돌판을 달구고 나무 받침과 돌판 집게를 준비하세요.',),
        "serving": '달군 돌판에 볶음을 옮겨 나무 받침에 올리고, 부추와 볶음참깨를 얹으세요. 피자치즈와 눈꽃치즈를 각각 담아 함께 내세요.',
        "review": '엑셀의 치즈돌판오징어 재료표에 문어·샐러드 재료가 섞여 있습니다. 이 표는 제외합니다. 고춧가루와 치즈 중량은 해당 메뉴의 앱 재료표를 따릅니다.',
        "reference": 'PDF 30쪽 / 조리메뉴얼 A71:E102',
    },
    '최종메뉴/쉐프짬뽕': {
        "source": 'a99269cd3fed972aaf8ca6dd49ae12bc550ef99fcae970037d1e9482795f44ee',
        "steps": (
            ('주재료 볶기', '달군 팬에 식용유를 두르고 오징어와 제육을 볶으세요.'),
            ('양념 넣기', '채소와 고춧가루를 넣고 볶다가 짬뽕소스를 넣으세요.'),
            ('냄비에 담기', '볶은 재료를 냄비로 옮기고 콩나물과 부추를 올리세요.'),
        ),
        "review": '엑셀의 셰프짬뽕탕과 같은 메뉴인지 확인해야 합니다. ‘80% 가량’이라는 표현이나 테이블 가열 방식은 확정 지시로 쓰지 않습니다.',
        "reference": '신메뉴 F200:J226',
    },
    '최종메뉴/아바이오징어순대SET': {
        "source": 'e37a7d58cb1592ba06243d91a41854a9dfa28579df54789d5935b1990201169c',
        "steps": (
            ('순대 데우기', '매장 조리 매뉴얼에 따라 오징어순대와 고기순대를 데우세요.'),
            ('버섯 데치기', '흰목이버섯을 데쳐 준비하세요.'),
            ('순서대로 담기', '부추를 깔고 버섯, 오징어순대, 고기순대 순으로 올리세요.'),
        ),
        "serving": '오징어무침, 백묵은지, 초장, 소금을 곁들이세요.',
        "review": '엑셀에는 순대 10분, 버섯 2분, 선택 안내 4분이 있습니다. 앱에 시간이 없어 확인 전까지 적용하지 않습니다. 백김치와 백묵은지 표기도 다릅니다.',
        "reference": '신메뉴 K200:O226',
    },
    '최종메뉴/오징어냉면': {
        "source": '356295ad83de644b51939dd5cd008c3c0864cd2400684e6657ea842d2f80d328',
        "review": '냉면다데기 표만으로 완성 메뉴를 정할 수 없습니다. 면을 익히는 방법과 오징어·양념을 합치는 순서, 제공 방법을 확인하세요.',
        "reference": '조리메뉴얼 U153:Y184',
    },
    '최종메뉴/오징어묵은지전': {
        "source": '237c6c9f3d71bc4d63a114fb918946a9bc3a9da9cb82179a8393a18eabfa7aed',
        "steps": (
            ('반죽 버무리기', '묵은지전 반죽에 손질한 오징어를 넣고 버무리세요.'),
            ('팬에 펼치기', '기름을 두른 팬에 반죽을 넓게 펴고 고추를 올리세요.'),
            ('양면 익히기', '앞뒤가 타지 않도록 불을 조절하며 양면을 익히세요.'),
        ),
        "serving": '접시에 담고 유자폰즈와 야채피클을 곁들이세요.',
        "review": '기존 표의 묵은지전반죽 450g과 신메뉴의 전반죽 250g에 묵은지를 따로 넣는 방식이 다릅니다. 두 방식을 섞지 않습니다. 고추 어슷썰기와 뒤집은 뒤 누르기도 확인 대상입니다.',
        "reference": 'PDF 37쪽 / 조리메뉴얼 F153:J184 / 신메뉴 F234:J260',
    },
    '최종메뉴/오징어숙회': {
        "source": 'be23442eea006f8f79aa8b4d574499210d5385feed4df98f442c3bbaa3da8575',
        "steps": (
            ('오징어와 버섯 데치기', '매뉴얼 기준에 따라 오징어와 흰목이버섯을 각각 데치세요.'),
            ('부추 깔기', '그릇에 부추를 깔아 주세요.'),
            ('숙회 올리기', '부추 위에 오징어와 흰목이버섯을 올리세요.'),
        ),
        "serving": '백묵은지와 초장을 곁들이세요.',
        "review": '앱은 각각 데치고, 참고자료는 함께 넣은 뒤 데치는 시간을 달리합니다. 오징어 약 20초, 버섯 약 1분은 원물 상태와 함께 확인해야 합니다.',
        "reference": 'PDF 38쪽 / 조리메뉴얼 F194:J225',
    },
    '최종메뉴/오징어초무침': {
        "source": 'bbebed9115533c9c7d1beeb8894ca9b3825db56eddef21006615bd8b0dc43990',
        "steps": (
            ('재료 준비', '삶은 오징어를 준비하세요.'),
            ('양념 넣기', '오징어에 무채와 미나리, 초무침소스와 나머지 양념을 넣으세요.'),
            ('버무리기', '재료와 양념을 함께 버무리세요.'),
        ),
        "serving": '오징어가 위에 보이게 담고 참깨를 뿌리세요.',
        "review": '앱은 삶은 오징어로 시작합니다. 참고자료의 2분 삶기와 찬물 헹구기를 다시 수행하지 않도록 삶은오징어 프랩에서 별도로 확인합니다.',
        "reference": 'PDF 34쪽 / 조리메뉴얼 F30:J61',
    },
    '최종메뉴/오징어튀김(반접시)': {
        "source": '0156729ebc9405e6375812dc9936bb2fda52e7db901fb8fe2c3c285dcca5cecc',
        "steps": (
            ('가루 묻히기', '오징어에 튀김가루를 묻히세요.'),
            ('반죽 입히기', '준비한 튀김반죽을 입히세요.'),
            ('튀기고 기름 빼기', '튀김끼리 붙지 않게 튀긴 뒤 기름을 빼세요.'),
        ),
        "serving": '유산지를 깐 접시에 담고 유자폰즈 소스를 곁들이세요.',
        "review": 'PDF의 반 접시 8개와 소스에 다진 청양고추를 넣는 방식은 확인 전까지 적용하지 않습니다. 튀김 온도와 시간은 앱에 없습니다.',
        "reference": 'PDF 33쪽 / 조리메뉴얼 A235:E266',
    },
    '최종메뉴/오징어튀김(한접시)': {
        "source": '0156729ebc9405e6375812dc9936bb2fda52e7db901fb8fe2c3c285dcca5cecc',
        "steps": (
            ('가루 묻히기', '오징어에 튀김가루를 묻히세요.'),
            ('반죽 입히기', '준비한 튀김반죽을 입히세요.'),
            ('튀기고 기름 빼기', '튀김끼리 붙지 않게 튀긴 뒤 기름을 빼세요.'),
        ),
        "serving": '유산지를 깐 접시에 담고 유자폰즈 소스를 곁들이세요.',
        "review": 'PDF의 한 접시 16개와 소스에 다진 청양고추를 넣는 방식은 확인 전까지 적용하지 않습니다. 튀김 온도와 시간은 앱에 없습니다.',
        "reference": 'PDF 33쪽 / 조리메뉴얼 A235:E266',
    },
    '최종메뉴/오징어해장탕': {
        "source": 'c21714a4d2344e71ed3415cebca0cb7274755acfd76ff05181a4adfa81fc4f36',
        "steps": (
            ('냄비에 담기', '무채, 콩나물, 손질한 오징어를 냄비에 담으세요.'),
            ('양념과 채소 올리기', '고춧가루와 채소를 올리세요.'),
            ('육수 붓기', '연포탕 육수를 부으세요.'),
        ),
        "serving": '계란과 김가루를 곁들이는 방법은 판매 품목에 맞게 확인해 주세요.',
        "review": 'PDF는 안주용, 엑셀 신메뉴는 1인분입니다. 계란·김가루를 내는 방식과 가열 방법을 구분해서 확인하세요. 자료의 ‘곱슬이’를 임의로 다른 이름으로 대체하지 않습니다.',
        "reference": 'PDF 40쪽 / 조리메뉴얼 K71:O102 / 신메뉴 U234:Y260',
    },
    '최종메뉴/해탄두상': {
        "source": '356295ad83de644b51939dd5cd008c3c0864cd2400684e6657ea842d2f80d328',
        "review": '세트 구성과 각 메뉴의 분량, 조리 시작 순서와 함께 내는 품목을 확인하세요. 다른 세트의 기준은 사용하지 않습니다.',
        "reference": '',
    },
    '최종메뉴/해탄한상': {
        "source": '356295ad83de644b51939dd5cd008c3c0864cd2400684e6657ea842d2f80d328',
        "review": '세트 구성과 각 메뉴의 분량, 조리 시작 순서와 함께 내는 품목을 확인하세요. 다른 세트의 기준은 사용하지 않습니다.',
        "reference": '',
    },
    '추가메뉴/공기밥': {
        "source": '356295ad83de644b51939dd5cd008c3c0864cd2400684e6657ea842d2f80d328',
        "review": '볶음밥에 쓰는 공기밥과 단품은 구분합니다. 한 그릇 분량과 제공 기준이 필요합니다.',
        "reference": 'PDF 39쪽',
    },
    '추가메뉴/눈꽃치즈／피자치즈': {
        "source": '356295ad83de644b51939dd5cd008c3c0864cd2400684e6657ea842d2f80d328',
        "review": '불치즈 메뉴의 곁들임과 단품 추가 기준을 구분합니다. 치즈별 계량·제공 방식을 확인하세요.',
        "reference": 'PDF 30쪽 / 조리메뉴얼 A102',
    },
    '추가메뉴/백묵은지': {
        "source": '356295ad83de644b51939dd5cd008c3c0864cd2400684e6657ea842d2f80d328',
        "review": '참고자료에는 다른 메뉴의 곁들임으로 등장합니다. 단품의 손질, 계량과 제공 방식을 확인하세요.',
        "reference": 'PDF 32·38쪽',
    },
    '추가메뉴/수육고기추가200그램': {
        "source": '356295ad83de644b51939dd5cd008c3c0864cd2400684e6657ea842d2f80d328',
        "review": 'PDF의 보쌈고기 추가 200g과 메뉴명은 대응하나, 절단·담음새와 곁들임은 별도로 확인하세요.',
        "reference": 'PDF 32쪽',
    },
    '추가메뉴/오징어만두튀김': {
        "source": '356295ad83de644b51939dd5cd008c3c0864cd2400684e6657ea842d2f80d328',
        "review": '엑셀은 짜장먹물만두입니다. 제품 일치 여부가 확인되지 않아 조리 시간과 제공 수량을 옮기지 않습니다.',
        "reference": '조리메뉴얼 K235:O266',
    },
    '추가메뉴/칼국수사리': {
        "source": '356295ad83de644b51939dd5cd008c3c0864cd2400684e6657ea842d2f80d328',
        "review": '칼국수 사리는 비빔칼국수나 백합칼국수와 별개입니다. 면의 상태, 가열 여부와 제공 방식을 확인하세요.',
        "reference": 'PDF 35·36쪽',
    },
    '프랩/냉면양념': {
        "source": '53ec12b63e2a7d080a3fd255ad11bed612753fb65e91ef54d51c79bd04e55256',
        "steps": (
            ('양념 섞기', '계량한 재료를 넣고 덩어리가 남지 않도록 섞으세요.'),
        ),
        "review": '엑셀의 냉면다데기와 앱의 냉면양념이 같은 배합인지, 숙성 조건을 공유하는지 확인하세요.',
        "reference": '조리메뉴얼 U153:Y184',
    },
    '프랩/반찬새우젓': {
        "source": 'e129f0f794483a4c88fdd9b563f8b827d02fef17712f190d1dbfa6e5b8da7000',
        "steps": (
            ('계량하기', '새우젓, 소주, 물, 고춧가루를 계량하세요.'),
            ('섞기', '계량한 재료를 함께 섞으세요.'),
        ),
        "serving": '썬 청양고추와 홍고추는 제공에 맞춰 얹으세요.',
        "review": '엑셀은 고추를 재료표에 포함합니다. 앱의 제공 단계에 맞춰 고추를 얹고, 혼합 단계로 옮기지 않습니다.',
        "reference": '조리메뉴얼 P71:T102',
    },
    '프랩/삶은오징어': {
        "source": '8a110bb2d779b713c2cd3611ebdd09bc3859936e121af63af0efe86954898617',
        "steps": (
            ('익히기', '무침용 오징어를 매뉴얼에 따라 끓는 물에 익히세요.'),
            ('헹구기', '익힌 오징어를 찬물에 헹구세요.'),
        ),
        "review": '무침 메뉴의 2분 기준과 숙회의 약 20초를 혼용하지 않습니다. 이 프랩의 제품 상태별 가열·보관 기준을 확인하세요.',
        "reference": 'PDF 34·42쪽 / 조리메뉴얼 F61·K184',
    },
    '프랩/삼겹수육': {
        "source": 'fb609f3cbb79654483d3b4c9054e3d4321820a2225d349b62e7a14daea79d9ed',
        "steps": (
            ('재료 넣기', '보쌈육수에 통삼겹을 넣고 뚜껑을 닫으세요.'),
            ('장비 절차 따르기', '매장 수육 설비에 정해진 가열·감압 절차에 따라 조리하세요.'),
        ),
        "review": '참고자료의 가열·대기 시간은 장비가 일치하는지 확인하기 전까지 옮기지 않습니다. 설비별 작업 절차는 매장 책임자 확인이 필요합니다.',
        "reference": 'PDF 32쪽 / 조리메뉴얼 U112:Y143',
    },
    '프랩/쌀밥': {
        "source": '8b8d99fc0dfb148e9fad38ec0e334cf3b551a0cfd74eb08cc25ce0530edf7d12',
        "review": '쌀과 물의 계량 기준, 취사·뜸 들이기 순서, 완성 후 처리 방법을 확인하세요.',
        "reference": '',
    },
    '프랩/야채피클': {
        "source": 'c77165632e1dd2cef659ba4c3bf4ce960cfaccec4c0d2b9e4e350d7ee2d0c28e',
        "review": 'PDF의 3~4일 숙성은 묵은지전 곁들임 설명입니다. 현행 피클 배합에 맞는 순서와 숙성·보관 조건을 확인하세요.',
        "reference": 'PDF 37쪽 / 조리메뉴얼 P112:T143',
    },
    '프랩/연포탕육수': {
        "source": 'f602b1c08079039fd794f1435b8dda11828866b538c1e1f1ac2d4750a181ea2b',
        "review": '재료표에 소스와 물이 기재돼 있습니다. 혼합 순서, 가열 여부, 보관 기준은 별도로 확인하세요.',
        "reference": 'PDF 35·41쪽 / 조리메뉴얼 P194:T225',
    },
    '프랩/오징어무침': {
        "source": '86e2a58742826d0bfcda567dd03662ee5578d4fad6605eeb82a9929aa78dc763',
        "steps": (
            ('계량하기', '삶은 오징어, 초무침소스, 미나리, 채소와 양념을 계량하세요.'),
            ('버무리기', '계량한 재료를 함께 버무리세요.'),
        ),
        "review": '참고자료의 접시 제공량과 프랩 한 번의 제조량을 구분하세요. 200g 담음새를 전체 소분 기준으로 쓰지 않습니다.',
        "reference": 'PDF 42쪽 / 조리메뉴얼 K153:O184',
    },
    '프랩/오징어묵은지전반죽': {
        "source": 'a4bfd5fd3ca7d97038d5a84115b4afb66dd114ea0251416930521264efd3929e',
        "steps": (
            ('재료 계량', '재료표에 맞춰 계량하세요.'),
            ('반죽 섞기', '가루가 고르게 섞일 때까지 저으세요.'),
        ),
        "review": '기존 묵은지전 반죽과 신규 전반죽의 배합이 다릅니다. 신규 전반죽의 보관 용기 지시와 기존 반죽의 보관 기준을 구분해야 합니다.',
        "reference": 'PDF 37쪽 / 조리메뉴얼 U194:Y225 / 신메뉴 A234:E260',
    },
    '프랩/초무침소스': {
        "source": 'bc8aeb14ba9c77f2fe20fd291afbaffd1b801f8000246989fff543ac15607031',
        "steps": (
            ('재료 계량', '재료표에 따라 비빔소스, 식초, 보쌈속을 계량하세요.'),
            ('소스 섞기', '계량한 세 가지 재료를 함께 섞으세요.'),
        ),
        "review": '혼합 순서와 냉장 보관 기간은 앱의 확인 요청을 유지합니다. 참고자료의 용량을 중량으로 바꾸지 않습니다.',
        "reference": 'PDF 34·36쪽 / 조리메뉴얼 U71:Y102',
    },
    '프랩/튀김반죽': {
        "source": '03af8c1a257ab1b97576106c3c972f1700e8d275462e952934dd8892f1ef61b9',
        "steps": (
            ('재료 계량', '튀김가루와 물을 계량하세요.'),
            ('반죽 섞기', '덩어리가 남지 않도록 섞으세요.'),
        ),
        "review": '참고자료의 반 바트는 용기 규격입니다. 반죽 계량 단위로 사용하지 않습니다.',
        "reference": 'PDF 33쪽 / 조리메뉴얼 U30:Y61·A266',
    },
}


def _guide_text(value):
    # Allow bold emphasis and line breaks only, including in administrator previews.
    safe = escape(value or "")
    return re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", safe).replace("\n", "<br>")


def _original_steps(recipe):
    """Keep new administrator text in its original order, without photo placeholders."""
    steps = recipe.get("steps", [])
    for step in steps:
        group = step.get("title", "").strip()
        first = True
        for position in range(1, max(1, len(step.get("photo_notes", []))) + 1):
            note = photo_note(step, position)
            title, description, caution = (
                (note.get(k) or "").strip() for k in ("title", "description", "caution")
            )
            if not (title or description or caution):
                continue
            title = re.sub(r"^\d+단계\s*[·.:)\-]\s*", "", title)
            if first and group and (len(steps) > 1 or not title):
                title = f"{group} · {title}" if title else group
            first = False
            yield title, description, caution


def _guide_html(recipe, guide, is_prep):
    parts = ['<div class="ht-guide">']

    def heading(text):
        parts.append(f'<div class="ht-title">{text}</div>')

    def notice(label, text, style="ht-pending"):
        parts.append(f'<div class="{style}"><b>{label}</b>{_guide_text(text)}</div>')

    prep = guide.get("preparation", recipe.get("preparation", []))
    if prep:
        heading("조리 전 준비")
        for line in prep:
            parts.append(f'<div class="ht-line">{_guide_text(line)}</div>')
    if guide:
        steps = [(title, body, "") for title, body in guide.get("steps", ())]
    else:
        steps = list(_original_steps(recipe))
    if steps:
        heading("제조 순서" if is_prep else "조리 순서")
        parts.append('<ol role="list">')
        for number, (title, body, caution) in enumerate(steps, 1):
            parts.append(f'<li><span class="ht-number">{number}</span><div class="ht-action">')
            if title:
                parts.append(f'<b>{_guide_text(title)}</b>')
            parts.append(_guide_text(body))
            if caution:
                notice("주의사항", caution, "ht-warn")
            parts.append("</div></li>")
        parts.append("</ol>")
    else:
        notice("제조 기준 확인 필요" if is_prep else "조리 기준 확인 필요",
               "등록된 순서가 없습니다. 진행 전 매장 책임자에게 확인하세요.")

    serving = guide.get("serving", recipe.get("serving_method", ""))
    checks = [recipe.get("review_note", "")]
    if serving and guide and "확인해 주세요" in serving:
        checks.append(serving)
    elif serving:
        heading("제공 방법")
        parts.append(f'<div class="ht-line">{_guide_text(serving)}</div>')
    if recipe.get("serving_caution"):
        notice("제공 시 주의", recipe["serving_caution"], "ht-warn")
    pending = "\n".join(s for s in checks if s)
    if pending and (steps or pending != "조리 순서와 제공법 확인이 필요합니다."):
        notice("매장 책임자 확인 필요", pending)
    parts.append("</div>")
    return "".join(parts)


def render_recipe_instructions(st, recipe_file, recipe, *, is_admin=False):
    key = recipe_file.parent.parent.name + "/" + recipe_file.parent.name
    entry = _DISPLAY_GUIDES.get(key)
    # A later edit, even in an unsaved preview, always takes priority over the approved text.
    guide = entry if entry and entry["source"] == _source_id(recipe) else {}
    st.markdown(_guide_html(recipe, guide, recipe_file.parent.parent.name == "프랩"),
                unsafe_allow_html=True)
    if not is_admin:
        return
    with st.expander("본사 검토용 · 조리 지시에서 제외"):
        if guide:
            st.write(guide["review"])
            if guide["reference"]:
                st.caption(guide["reference"])
            else:
                st.caption("참고자료에서 같은 메뉴의 독립된 조리법을 확인하지 못했습니다.")
        else:
            st.caption("등록 내용이 검토본과 달라 현재 입력한 문구를 표시합니다.")
        if guide and guide.get("steps"):
            st.markdown("**앱 원문과 비교**")
            original = [*recipe.get("preparation", [])]
            for title, body, caution in _original_steps(recipe):
                original.extend([title, body, caution])
            original.extend([recipe.get("serving_method"), recipe.get("serving_caution")])
            for value in original:
                if value:
                    st.text(value.replace("**", ""))
