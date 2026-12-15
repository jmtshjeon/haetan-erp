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

    with st.form(key):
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
    .ht-note{border-top:1px solid #edf0f5;padding-top:16px;color:#202535;font-weight:700}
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
                render_prep_batch(st, prep_name, yield_weight, prep_rows, f"{category}/{menu}")

    st.divider()
    render_recipe_instructions(st, recipe_file, recipe, photos)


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


def render_prep_batch(st, name, weight, rows, menu_key):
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
    render_recipe_instructions(st, recipe_file, recipe, {})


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


def render_recipe_instructions(st, recipe_file, recipe, photos):
    st.markdown('<div class="ht-title">조리 순서</div>', unsafe_allow_html=True)
    if recipe.get("review_note"):
        st.caption(recipe["review_note"])
    if recipe.get("preparation"):
        st.markdown("#### 조리 전 준비")
        st.markdown("\n".join(f"- {item}" for item in recipe["preparation"]))
    number = 0
    for index, step in enumerate(recipe["steps"], start=1):
        if len(recipe["steps"]) > 1:
            st.markdown(f"**{step['title']}**")
        for position in range(1, max(3, len(step.get("photo_notes", []))) + 1):
            note = photo_note(step, position)
            photo = step_photo(recipe_file.parent, note, photos, index, position)
            if not photo and not any(note.get(k) for k in ("title", "description", "caution")):
                continue
            number += 1
            title = note.get("title") or (step.get("title", "") if len(recipe["steps"]) == 1 else "")
            title = re.sub(r"^\d+단계\s*[·.:)\-]\s*", "", title)
            st.markdown(f'<div class="ht-note"><span class="ht-number">{number}</span>{escape(title)}</div>',
                        unsafe_allow_html=True)
            if photo:
                st.image(str(photo) if isinstance(photo, Path) else photo, width=250)
            if note.get("description"):
                st.write(note["description"])
            caution = note.get("caution", "").strip()
            if caution:
                st.markdown(f'<small style="color:#a12a35">주의사항 · {escape(caution)}</small>',
                            unsafe_allow_html=True)
    if not number:
        st.caption("조리 설명 추가 예정")
    st.divider()
    st.markdown('<div class="ht-title">제공 방법</div>', unsafe_allow_html=True)
    st.write(recipe.get("serving_method") or "제공 방법 추가 예정")
    serving_caution = recipe.get("serving_caution", "").strip()
    if serving_caution:
        st.markdown(
            f'<small style="color:#d32f2f">주의사항 · {escape(serving_caution)}</small>',
            unsafe_allow_html=True,
        )
