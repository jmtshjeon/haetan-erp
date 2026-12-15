"""Read-only Supabase connection check for Haetan cost/recipe app."""
import streamlit as st
import psycopg

st.set_page_config(page_title="해탄 DB 연결 확인", page_icon="🔒")
st.title("해탄 조리·원가관리 DB 연결 확인")
st.caption("읽기 전용 테스트입니다. 기존 SQLite 데이터나 Supabase 데이터를 변경하지 않습니다.")

if st.button("Supabase 연결 확인", type="primary"):
    try:
        config = st.secrets["connections"]["supabase"]
                 st.write("연결 사용자:", config["user"])
        with psycopg.connect(
            host=config["host"],
            port=int(config["port"]),
            dbname=config["dbname"],
            user=config["user"],
            password=config["password"],
            sslmode="require",
            connect_timeout=10,
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM public.ingredients")
                ingredient_count = cursor.fetchone()[0]
                cursor.execute("SELECT count(*) FROM public.menu_bom")
                recipe_count = cursor.fetchone()[0]
        st.success("Supabase 연결 성공")
        st.write(f"식재료: {ingredient_count}건 / 레시피 구성: {recipe_count}건")
    except Exception as error:
        st.error(f"연결 실패: {type(error).__name__}")
        st.code(str(error).replace(config["password"], "[비밀번호 숨김]"))
