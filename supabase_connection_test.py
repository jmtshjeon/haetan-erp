import streamlit as st
import psycopg

# 앱 기본 설정
st.set_page_config(
    page_title="해탄 조리·원가관리 DB 연결 확인",
    page_icon="🔒"
)

st.title("해탄 조리·원가관리 DB 연결 확인")
st.caption("Supabase 연결 상태를 확인하는 읽기 전용 테스트입니다.")

# Supabase 연결 테스트
if st.button("Supabase 연결 확인", type="primary"):

    try:
        # Streamlit Secrets에서 연결 정보 가져오기
        config = st.secrets["connections"]["supabase"]

        # 연결 설정 확인
        st.info("Supabase 연결을 시도합니다.")
        st.write("연결 서버:", config["host"])
        st.write("연결 포트:", config["port"])
        st.write("연결 사용자:", config["user"])

        # PostgreSQL 연결
        with psycopg.connect(
            host=config["host"],
            port=int(config["port"]),
            dbname=config["dbname"],
            user=config["user"],
            password=config["password"],
            sslmode="require",
            connect_timeout=10
        ) as conn:

            with conn.cursor() as cursor:

                # 식재료 데이터 확인
                cursor.execute(
                    "SELECT COUNT(*) FROM public.ingredients"
                )
                ingredient_count = cursor.fetchone()[0]

                # 레시피 데이터 확인
                cursor.execute(
                    "SELECT COUNT(*) FROM public.menu_bom"
                )
                recipe_count = cursor.fetchone()[0]

                # 메뉴 판매가격 확인
                cursor.execute(
                    "SELECT COUNT(*) FROM public.menu_prices"
                )
                menu_count = cursor.fetchone()[0]

                # 단가 변경 이력 확인
                cursor.execute(
                    "SELECT COUNT(*) FROM public.price_history"
                )
                history_count = cursor.fetchone()[0]

        st.success("Supabase 데이터베이스 연결 성공!")

        st.write("식재료:", ingredient_count, "건")
        st.write("레시피 구성:", recipe_count, "건")
        st.write("메뉴 판매가격:", menu_count, "건")
        st.write("단가 변경 이력:", history_count, "건")

    except psycopg.OperationalError as error:

        st.error("Supabase 연결 실패")

        # 비밀번호 등 민감정보는 표시하지 않음
        error_text = str(error).lower()

        if "password authentication failed" in error_text:
            st.warning("데이터베이스 사용자 이름 또는 비밀번호 인증에 실패했습니다.")

        elif "could not translate host name" in error_text:
            st.warning("데이터베이스 서버 주소를 확인해야 합니다.")

        elif "timeout" in error_text or "timed out" in error_text:
            st.warning("데이터베이스 연결 시간이 초과되었습니다.")

        else:
            st.warning("데이터베이스 연결 설정을 확인해야 합니다.")

        st.write("오류 종류:", type(error).__name__)

    except Exception as error:

        st.error("테스트 실행 중 오류 발생")
        st.write("오류 종류:", type(error).__name__)
        st.warning("연결 설정 또는 데이터 테이블을 확인해야 합니다.")
