"""해탄 데이터 추가·수정 요청 접수 및 관리. 기존 PostgreSQL 연결 함수를 사용한다."""
from contextlib import closing
from html import escape
from uuid import uuid4
import psycopg
import streamlit as st

MENU = "데이터 요청 관리"
TYPES = ("식재료 추가", "메뉴 추가", "원가·단가 확인 및 수정", "레시피 정보 수정", "기타 개선 의견")
LEGACY = ("원가·단가 수정", "레시피 수정", "시스템 개선", "기타 건의")
STATES = ("접수", "검토 중", "처리 완료", "반려")
COLORS = ("#293680", "#965300", "#08765b", "#606a78")
SIZE = 8
UNAVAILABLE = "요청 내역을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요."


BOARD = "데이터 요청 목록"
PIN_HINT = "숫자 4~6자리를 입력해 주세요. 앞자리 0도 사용할 수 있습니다."
LOCKED = "비밀번호를 5회 잘못 입력해 잠겼습니다. 잠금 시작 10분 후 다시 시도해 주세요."


def _valid(pin):
    return isinstance(pin, str) and 4 <= len(pin) <= 6 and pin.isascii() and pin.isdecimal()


def _hasher():
    from argon2 import PasswordHasher, Type
    return PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1, type=Type.ID)


def _public_page(connect, role, before=None):
    if role() not in ("viewer", "admin"):
        raise PermissionError
    boundary = " AND id < ?" if before is not None else ""
    params = (before, SIZE + 1) if before is not None else (SIZE + 1,)
    with closing(connect()) as db:
        return db.execute("""SELECT id, to_char(created_at AT TIME ZONE 'Asia/Seoul','YYYY.MM.DD'),
            category, title, status FROM haetan_hq.hq_requests
            WHERE pin_hash IS NOT NULL""" + boundary + " ORDER BY id DESC LIMIT ?", params).fetchall()


def _unlock(connect, role, number, pin):
    who = role()
    if who not in ("viewer", "admin"):
        raise PermissionError
    if who != "admin" and not _valid(pin):
        return PIN_HINT, None
    with connect() as db:
        if who != "admin":
            from argon2.exceptions import VerifyMismatchError, VerificationError
            # 같은 글을 동시에 확인해도 실패 횟수는 잠금 안에서 한 번씩만 변경한다.
            row = db.execute("""SELECT pin_hash, pin_failures, pin_locked_until > clock_timestamp()
                FROM haetan_hq.hq_requests WHERE id=? AND pin_hash IS NOT NULL FOR UPDATE""",
                (number,)).fetchone()
            if not row:
                return "요청을 찾을 수 없습니다.", None
            hashed, failures, locked = row
            if locked:
                return LOCKED, None
            try:
                _hasher().verify(hashed, pin)
            except VerifyMismatchError:
                attempts = failures + 1
                if attempts >= 5:
                    db.execute("""UPDATE haetan_hq.hq_requests SET pin_failures=0,
                        pin_locked_until=clock_timestamp()+interval '10 minutes' WHERE id=?""", (number,))
                    return LOCKED, None
                db.execute("""UPDATE haetan_hq.hq_requests SET pin_failures=?, pin_locked_until=NULL
                            WHERE id=?""", (attempts, number))
                return f"비밀번호가 일치하지 않습니다. 남은 횟수 {5-attempts}회", None
            except VerificationError:
                return UNAVAILABLE, None
            if failures or locked is not None:
                db.execute("""UPDATE haetan_hq.hq_requests SET pin_failures=0, pin_locked_until=NULL
                           WHERE id=?""", (number,))
        data = db.execute("""SELECT title, status, details, reply FROM haetan_hq.hq_requests
                           WHERE id=? AND pin_hash IS NOT NULL""", (number,)).fetchone()
        return ("", data) if data else ("요청을 찾을 수 없습니다.", None)


@st.dialog("요청 상세")
def _open_request(connect, role, number):
    who = role()
    if who not in ("viewer", "admin"):
        return
    if st.session_state.get(f"hq-close-{number}"):
        st.rerun()
    box = st.empty()
    pin = ""
    if who != "admin":
        with box.container():
            with st.form(f"hq-check-{number}", clear_on_submit=True):
                st.caption("등록할 때 설정한 비밀번호를 입력해 주세요.")
                pin = st.text_input("게시글 비밀번호", type="password", autocomplete="off",
                                    placeholder="숫자 4~6자리")
                submit = st.form_submit_button("확인", type="primary", width="stretch")
        if not submit:
            return
    try:
        message, data = _unlock(connect, role, number, pin)
    except (psycopg.Error, ImportError, ValueError, RuntimeError):
        st.error(UNAVAILABLE)
        return
    if message:
        st.warning(message)
        return
    title, status, details, reply = data
    # 이번 다이얼로그에만 렌더링하고 열람 권한, 본문, 답변을 캐시하지 않는다.
    with box.container():
        st.html(f'<div style="overflow-wrap:anywhere">{_badge(status)} '
                f'<strong>{escape(title)}</strong></div>')
        st.markdown("**요청 내용**")
        st.text(details)
        st.divider()
        st.markdown("**개발자 답변**")
        if reply:
            st.text(reply)
        else:
            st.caption("아직 등록된 답변이 없습니다.")
    if st.button("목록으로", width="stretch", key=f"hq-close-{number}"):
        st.rerun()


def _go_board():
    st.session_state.update(franchise_menu=BOARD, hq_bookmarks=[], hq_scroll=True)


def _turn(bookmarks):
    st.session_state.update(hq_bookmarks=bookmarks, hq_scroll=True)


def board(connect, role):
    if role() not in ("viewer", "admin"):
        return
    if st.session_state.pop("hq_scroll", False):
        # 홈 하단에서 진입해도 최신 접수 건부터 표시한다. 사용자 입력은 포함하지 않는다.
        st.html("""<script>requestAnimationFrame(() => {
          document.querySelector('[data-testid="stMain"]')?.scrollTo(0,0);
        });</script>""", unsafe_allow_javascript=True)
    st.subheader(BOARD)
    st.caption("제목은 가맹점에 공개됩니다. 요청 내용과 개발자 답변은 게시글 비밀번호로 확인하세요."
               if role() == "viewer" else "관리자는 비밀번호 없이 열람할 수 있습니다. 답변은 데이터 요청 관리에서 작성하세요.")
    marks = st.session_state.get("hq_bookmarks", [])
    try:
        rows = _public_page(connect, role, marks[-1] if marks else None)
    except psycopg.Error:
        st.error(UNAVAILABLE)
        return
    st.html("""<style>
    .st-key-panel-board .board-item{display:grid;grid-template-columns:110px minmax(100px,1fr) minmax(120px,2.5fr) 88px;
      gap:12px;align-items:center;color:#59657b;font-size:.91rem;word-break:keep-all}
    .board-item strong{color:#232832;overflow-wrap:anywhere;word-break:normal}
    .board-item .board-state{text-align:center}
    .st-key-panel-board [data-testid="stHorizontalBlock"]{display:grid!important;
      grid-template-columns:minmax(0,1fr) 96px;align-items:center;gap:12px!important}
    .st-key-panel-board [data-testid="stColumn"]{width:100%!important;min-width:0!important}
    .st-key-panel-board .board-label{padding-right:108px;font-weight:600}
    .st-key-panel-board hr{margin:.25rem 0}
    @media(max-width:900px){
      .st-key-panel-board .board-item.board-label{display:none!important}
      .st-key-panel-board .board-item{display:flex;flex-wrap:wrap;gap:7px;font-size:.83rem}
      .board-item strong{width:100%;font-size:.98rem}
      .board-item .board-state{order:-1}
      .st-key-panel-board [data-testid="stHorizontalBlock"]{grid-template-columns:1fr}
    }</style>""")
    with st.container(key="panel-board"):
        if not rows:
            st.caption("게시판에 등록된 요청이 없습니다.")
        else:
            st.html('<div class="board-item board-label"><span>접수일</span><span>요청 유형</span>'
                    '<span>제목</span><span class="board-state">처리 상태</span></div>')
        for number, date, kind, title, status in rows[:SIZE]:
            st.divider()
            info, action = st.columns([5, 1], vertical_alignment="center")
            info.html(f'<div class="board-item"><span>{date}</span><span>{escape(kind)}</span>'
                      f'<strong>🔒 {escape(title)}</strong><span class="board-state">{_badge(status)}</span></div>')
            if action.button("상세 보기", key=f"board-read-{number}", width="stretch"):
                _open_request(connect, role, number)
    if marks or len(rows) > SIZE:
        with st.container(horizontal=True, horizontal_alignment="center"):
            st.button("← 이전", disabled=not marks, on_click=_turn, args=(marks[:-1],))
            st.caption(f"{len(marks)+1}페이지")
            st.button("다음 →", disabled=len(rows) <= SIZE, on_click=_turn,
                      args=(marks+[rows[SIZE-1][0]] if len(rows)>SIZE else marks,))
    st.button("홈으로", on_click=st.session_state.update, kwargs={"franchise_menu": "홈"}, width="stretch")


def _add(connect, role, token, store, kind, title, details, pin):
    if role() not in ("viewer", "admin"):
        raise PermissionError
    if not _valid(pin):
        raise ValueError(PIN_HINT)
    if kind not in TYPES:
        raise ValueError("지원하지 않는 요청 유형입니다.")
    from argon2.exceptions import HashingError
    try:
        hashed = _hasher().hash(pin)
    except HashingError:
        raise ValueError("비밀번호 처리 실패") from None
    with connect() as db:
        db.execute("""INSERT INTO haetan_hq.hq_requests
            (submission_id,store_name,category,title,details,pin_hash) VALUES (?,?,?,?,?,?)
            ON CONFLICT (submission_id) DO NOTHING""", (token, store, kind, title, details, hashed))


def _read(connect, role, sql, params=()):
    if role() != "admin":
        raise PermissionError
    with closing(connect()) as db:
        return db.execute(sql, params).fetchall()


def _save(connect, role, number, revision, status, reply):
    if role() != "admin":
        raise PermissionError
    with connect() as db:
        result = db.execute("""UPDATE haetan_hq.hq_requests
            SET status=?, reply=?, updated_at=now(), revision=revision+1
            WHERE id=? AND revision=?""", (status, reply, number, revision))
        return result.rowcount == 1


@st.dialog("데이터 추가·수정 요청")
def _dialog(connect, role, token):
    if role() not in ("viewer", "admin") or st.session_state.get("hq_token") != token:
        return
    if st.session_state.get("hq_done") == token:
        st.success("요청이 접수되었습니다. 요청하신 내용을 본사에서 확인하겠습니다.")
        if st.button("닫기", width="stretch"):
            st.rerun()
        return
    st.caption("제목은 다른 가맹점에도 공개됩니다. 매장명이나 개인정보는 제목에 적지 마세요.")
    with st.form("hq-submit-" + token):
        store = st.text_input("가맹점명", placeholder="예) 해탄 ○○점", max_chars=80).strip()
        kind = st.selectbox("요청 유형", TYPES, index=None, placeholder="유형을 선택해 주세요")
        title = st.text_input("제목", placeholder="예) 식재료 단가 확인 요청", max_chars=120).strip()
        details = st.text_area("상세 내용", height=100, max_chars=4000,
                               placeholder="식재료명 또는 메뉴명과 요청 사항을 입력해 주세요.").strip()
        pin = st.text_input("게시글 비밀번호 (필수)", type="password", autocomplete="new-password",
                            placeholder="숫자 4~6자리")
        st.caption("요청 내용과 답변 확인에 필요합니다. 앱 로그인 비밀번호와 다르게 설정하세요.")
        submit = st.form_submit_button("요청 등록", type="primary", width="stretch")
    if submit:
        if not all((store, kind, title, details)) or kind not in TYPES:
            st.warning("가맹점명, 요청 유형, 제목, 상세 내용을 모두 입력해 주세요.")
            return
        if not _valid(pin):
            st.warning(PIN_HINT)
            return
        try:
            _add(connect, role, token, store, kind, title, details, pin)
        except (psycopg.Error, ValueError, ImportError, RuntimeError):
            st.error("접수를 확인하지 못했습니다. 이 창에서 다시 등록해 주세요.")
            return
        st.session_state["hq_done"] = token
        st.rerun(scope="fragment")


def feedback(connect, role):
    if role() not in ("viewer", "admin"):
        return
    st.markdown("""<style>
    .stApp .st-key-panel-feedback{padding:9px 18px;border-radius:14px}
    .st-key-panel-feedback [data-testid="stHorizontalBlock"]{
      display:grid!important;grid-template-columns:max-content 106px 176px!important;
      justify-content:center!important;align-items:center!important;gap:12px!important}
    .st-key-panel-feedback [data-testid="stColumn"]{width:100%!important;min-width:0!important}
    .st-key-panel-feedback div:has(> .hq-hint){margin-bottom:0!important}
    .st-key-panel-feedback .hq-hint{display:flex;align-items:center;justify-content:center;
      min-height:40px;font-size:.94rem;color:#606c80;word-break:keep-all;text-align:center}
    .stApp .st-key-panel-feedback button{min-height:40px}
    .st-key-panel-feedback button p{font-size:.9rem;white-space:nowrap}
    @media(max-width:820px){
      .stApp .st-key-panel-feedback{padding:13px 14px}
      .st-key-panel-feedback [data-testid="stHorizontalBlock"]{
        grid-template-columns:minmax(0,2fr) minmax(0,3fr)!important;gap:0 8px!important}
      .st-key-panel-feedback [data-testid="stColumn"]:first-child{grid-column:1/-1}
      .stApp .st-key-panel-feedback button{padding:3px 4px!important}
      .st-key-panel-feedback button p{font-size:.84rem;white-space:normal;word-break:keep-all}
      .st-key-panel-feedback .hq-hint{min-height:0;font-size:.9rem;line-height:1.55;
        text-wrap:balance;padding-bottom:9px}
      .stApp .st-key-panel-feedback button{min-height:44px;max-width:300px;margin:auto;display:flex}
    }</style>""", unsafe_allow_html=True)
    with st.container(key="panel-feedback"):
        text, listing, action = st.columns([4, 1, 2], vertical_alignment="center")
        text.markdown('<div class="hq-hint">식재료·메뉴 추가 및 원가 정보 확인이 필요하신가요?</div>',
                      unsafe_allow_html=True)
        listing.button("요청 목록", key="hq-list-open", on_click=_go_board, width="stretch")
        if action.button("추가·수정 요청하기 →", key="hq-open", width="stretch"):
            token = str(uuid4())
            st.session_state["hq_token"] = token
            _dialog(connect, role, token)


def _badge(state):
    color = COLORS[STATES.index(state)]
    return (f'<span style="color:{color};background:{color}10;padding:4px 9px;'
            f'border-radius:9px;white-space:nowrap;font-size:.85rem;font-weight:650">{state}</span>')


def summary(connect, role, enter_admin):
    if role() != "admin":
        return
    with st.container(key="panel-hq-summary"):
        left, right = st.columns([3, 1], vertical_alignment="center")
        left.markdown(f"#### {MENU}")
        try:
            counts = dict(_read(connect, role,
                "SELECT status,count(*) FROM haetan_hq.hq_requests GROUP BY status"))
            left.markdown('<div style="display:flex;flex-wrap:wrap;gap:10px 17px">' +
                          "".join(f'<span>{_badge(k)} {counts.get(k, 0)}건</span>' for k in STATES)
                          + '</div>', unsafe_allow_html=True)
        except psycopg.Error:
            left.caption(UNAVAILABLE)
        right.button("요청 관리 바로가기 →", on_click=enter_admin, args=(MENU,), width="stretch")


def _page(connect, role, store, kind, state, offset):
    filters, params = [], []
    if store:
        filters.append("strpos(lower(store_name),lower(?)) > 0")
        params.append(store)
    if kind != "전체":
        filters.append("category=?")
        params.append(kind)
    if state != "전체":
        filters.append("status=?")
        params.append(state)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    return _read(connect, role, """SELECT id, store_name, category, title, status,
        to_char(created_at AT TIME ZONE 'Asia/Seoul','YYYY-MM-DD HH24:MI')
        FROM haetan_hq.hq_requests""" + where + " ORDER BY id DESC LIMIT ? OFFSET ?",
        (*params, SIZE + 1, offset))


def _select(number=None, page=None):
    st.session_state["hq_selected"] = number
    if page is not None:
        st.session_state["hq_page"] = page


def _detail(connect, role, number):
    rows = _read(connect, role, """SELECT store_name, category, title, details, status,
        reply, revision, pin_hash IS NOT NULL, to_char(created_at AT TIME ZONE 'Asia/Seoul','YYYY-MM-DD HH24:MI'),
        to_char(updated_at AT TIME ZONE 'Asia/Seoul','YYYY-MM-DD HH24:MI')
        FROM haetan_hq.hq_requests WHERE id=?""", (number,))
    if not rows:
        st.warning("요청을 찾을 수 없습니다.")
        return
    store, kind, title, details, state, reply, revision, published, created, changed = rows[0]
    with st.container(key="panel-hq-detail"):
        st.markdown(f"#### 접수번호 {number}")
        st.text(f"{store}  ·  {kind}  ·  {created}")
        st.markdown('<div style="font-weight:700;overflow-wrap:anywhere">' + escape(title) +
                    '</div>', unsafe_allow_html=True)
        st.text(details)
        st.divider()
        if revision:
            st.caption("최근 처리 " + changed)
        st.caption("답변은 게시글 비밀번호를 확인한 사용자에게 표시됩니다." if published
                   else "기존 비공개 요청입니다. 답변은 관리자만 볼 수 있습니다.")
        with st.form(f"hq-edit-{number}-{revision}"):
            status = st.selectbox("처리 상태", STATES, index=STATES.index(state))
            answer = st.text_area("개발자 답변" if published else "관리자 답변", value=reply, height=130, max_chars=4000)
            save = st.form_submit_button("처리 내용 저장", type="primary", width="stretch")
        if save and status in STATES:
            try:
                saved = _save(connect, role, number, revision, status, answer.strip())
            except (psycopg.Error, ValueError):
                st.error("저장을 확인하지 못했습니다. 내역을 다시 확인해 주세요.")
                return
            if not saved:
                st.warning("다른 관리자가 먼저 수정했습니다. 최신 내용을 확인해 주세요.")
                return
            st.session_state["hq_saved"] = number
            _select()
            st.rerun()


def manage(connect, role):
    if role() != "admin":
        return
    st.subheader(MENU)
    if st.session_state.get("hq_selected"):
        st.button("← 요청 목록", on_click=_select)
        try:
            _detail(connect, role, st.session_state["hq_selected"])
        except psycopg.Error:
            st.error(UNAVAILABLE)
        return
    saved = st.session_state.pop("hq_saved", None)
    if saved:
        st.success(f"접수번호 {saved}의 처리 상태와 답변을 저장했습니다.")
    # 이전 유형은 과거 접수 건이 있는 경우에만 관리자 필터에 노출합니다.
    try:
        used = {row[0] for row in _read(connect, role,
            "SELECT DISTINCT category FROM haetan_hq.hq_requests")}
    except psycopg.Error:
        st.error(UNAVAILABLE)
        return
    options = ("전체", *TYPES, *(name for name in LEGACY if name in used))
    with st.container(key="panel-hq-list"):
        last = st.session_state.get("hq_filters", ("", "전체", "전체"))
        for key, value in zip(("hq-search", "hq-kind", "hq-status"), last):
            st.session_state.setdefault(key, value)
        a, b, c = st.columns([1.4, 1, 1])
        store = a.text_input("가맹점명 검색", max_chars=80, key="hq-search").strip()
        kind = b.selectbox("요청 유형", options, key="hq-kind")
        state = c.selectbox("처리 상태", ("전체", *STATES), key="hq-status")
        filters = (store, kind, state)
        if st.session_state.get("hq_filters") != filters:
            st.session_state["hq_filters"] = filters
            _select(page=0)
        page = st.session_state.get("hq_page", 0)
        try:
            rows = _page(connect, role, *filters, page * SIZE)
        except psycopg.Error:
            st.error(UNAVAILABLE)
            return
        if not rows:
            st.caption("조건에 맞는 요청이 없습니다.")
        for number, name, category, title, status, date in rows[:SIZE]:
            st.divider()
            info, button = st.columns([5, 1], vertical_alignment="center")
            info.markdown(f'<div style="overflow-wrap:anywhere">{_badge(status)} '
                          f'<strong>{escape(title)}</strong></div>'
                          f'<div style="color:#606c80;font-size:.87rem;margin-top:7px;overflow-wrap:anywhere">'
                          f'#{number} · {escape(name)} · {escape(category)} · {date}</div>',
                          unsafe_allow_html=True)
            button.button("상세 보기", key=f"hq-view-{number}", on_click=_select,
                          args=(number,), width="stretch")
        if page or len(rows) > SIZE:
            prev, nxt = st.columns(2)
            prev.button("← 이전", disabled=not page, on_click=_select, args=(None, page-1))
            nxt.button("다음 →", disabled=len(rows) <= SIZE, on_click=_select, args=(None, page+1))
