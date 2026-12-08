# 모두의 가계부

지출을 기록하고 다음 날 절약 포인트를 정산해 농장과 집을 키우는 가계부 게임입니다. 웹 화면과 계정별 데이터 저장에 Supabase를 사용합니다. 계정은 아이디와 숫자 5자리 비밀번호 번호로 만들며, 프로필, 게임 설정, 지출과 포인트를 Supabase에 저장합니다.

## Supabase 설정

1. Supabase 프로젝트를 만들고 SQL Editor에서 [`supabase_schema.sql`](supabase_schema.sql)을 실행합니다. 기존 프로젝트도 같은 파일을 다시 실행하면 포인트·농장·집·일일 정산 테이블이 추가됩니다.
2. 프로젝트 URL을 `.env`의 `SUPABASE_URL`에 입력합니다. 서버 전용 키는 로컬 `.env`에서 읽습니다. `.env`는 공개 저장소에 올리거나 브라우저 코드에서 사용하지 마세요.

```sh
python3 server.py
```

`.env.example`을 참고해 `.env`를 구성할 수 있습니다. 호스트 환경 변수는 `.env` 값보다 우선합니다. 서버는 기본으로 `http://127.0.0.1:8000`에서 실행됩니다. Supabase URL이 없으면 데이터 API는 동작하지 않습니다. 각 사용자는 아이디, 비밀번호 번호, 이름, 성별, 국가 코드, 연령대, 직업, 통화 값을 입력합니다.

홈 화면을 불러온 뒤 Groq 브라우저 검색으로 통계청·KOSIS 등 공식 통계기관 자료를 조회합니다. 프로필에 맞는 통계를 우선 사용하고, 없으면 국가 전체 가구 통계로 하루 예산을 계산합니다. 통계 범위와 출처를 표시하며 공식 도메인·금액·연도를 검증한 결과를 `cohort_benchmarks`에 최대 180일 캐시합니다. 하루 예산과 다음 날 정산은 검증된 다섯 지출 분류의 월평균 합계를 해당 월의 날짜 수로 나눠 계산합니다. Groq 키는 서버 환경 변수 `GROQ_API_KEY`에 설정하며 앱 화면에는 표시하지 않습니다.

`supabase_schema.sql`을 다시 실행해 연구 결과 캐시 테이블을 추가하세요. 통계 자료 출처는 자산 마을의 하루 예산 설명에서 직접 열 수 있습니다. 매일 한국 시간 오전 5시 이후 전날의 지출 합계를 해당 날짜의 하루 예산에서 빼고, 남은 금액을 1P 단위로 한 번 정산합니다. 오전 5시 전에 앱을 열어도 정산하지 않으며, 서버가 그 시각에 실행 중이지 않았다면 이후 앱을 열 때 전날만 정산합니다. 정산 기록은 당시 적용한 하루 예산과 전날 지출을 함께 보여줍니다. 따라서 연구 기준이 바뀌면 과거 정산과 오늘의 하루 예산이 다를 수 있습니다. 정산된 포인트로 농장(지역·작물·동물)과 집(인테리어·방·반려동물)을 확장할 수 있고, 순위는 보유 포인트 기준입니다. 앱 창을 닫으면 서버가 종료 신호를 받고 포트를 닫습니다.

`python3 server.py`를 다시 실행했는데도 기존 서버 화면이 계속 보이면, 먼저 기존 서버를 정상 종료한 뒤 다시 시작하세요. 이미 실행 중인 Python 서버는 소스 파일을 자동으로 다시 읽지 않으며, 포트가 사용 중인 상태에서 새 서버 실행을 시도하면 `EADDRINUSE`로 종료됩니다. 창이나 탭을 닫으면 서버 종료를 예약하고 5초 이내에 포트를 닫습니다.

기존 Supabase 프로젝트에 지역·인테리어 선택을 저장하려면 최신 `supabase_schema.sql`을 실행하세요. `farm_choices`, `house_choices` JSONB 열을 추가합니다.

관리자 페이지는 `role='admin'`인 계정에만 표시되고 서버 API도 권한을 검사합니다. 최초 운영 관리자 아이디는 `admin1`입니다. 새 설치 또는 기존 DB에 최신 [`supabase_schema.sql`](supabase_schema.sql)을 실행하면 `admin1` 계정이 관리자 역할로 지정됩니다. `admin`으로 시작하는 아이디는 가입 중 신청 동의를 받아야 신청서로 등록되며, `admin1`이 관리자 페이지의 **관리자 계정 신청 목록**에서 승인한 뒤에만 관리자 계정이 만들어집니다. 관리자 페이지는 접속 IP와 브라우저 세션 정보도 기록합니다. 최근 15분 동안 활동한 세션을 현재 접속자로 보여줍니다.

비밀번호 번호는 요청한 5자리 형식으로 PBKDF2 해시 저장됩니다. PIN 해시는 계정마다 무작위 salt를 사용해 PBKDF2로 계산합니다. PIN 길이가 짧으므로 서비스는 HTTPS와 로그인 시도 제한이 적용되는 신뢰할 수 있는 환경에서 운영하세요. 세션 쿠키는 HttpOnly로 발급하며 원문 토큰은 DB에 저장하지 않습니다.

## 기능

- **자산 마을**에서 퀘스트를 완료하고 집과 의상을 바꿉니다.
- **지출 기록**에서 입력한 지출과 분류별 합계를 확인합니다.
- **AI 도우미**는 홈 화면의 공식 통계 아래에서 사용할 수 있습니다. 서버의 `GROQ_API_KEY` 환경 변수로 작동하며, 대화 생성 시 최근 지출 일부가 Groq API로 전송됩니다. 명시적으로 요청하면 지출 기록, 집/의상 변경, 퀘스트 완료/설정, 게임 보상 및 이름 설정을 앱에 반영합니다.
- **게임 편집기**에서 보상과 아이템 이름을 조정합니다.

프로필 입력과 게임 기록은 로그인한 계정에 연결된 Supabase 테이블에 저장됩니다. 기존 로컬 데이터 파일의 기록은 자동 이관되지 않습니다.

Groq에서 모델 권한 오류가 발생하면 서버는 `openai/gpt-oss-20b`와 `llama-3.3-70b-versatile`을 차례로 시도합니다. 기본 모델은 `GROQ_MODEL`로 바꿀 수 있습니다. 조직이나 프로젝트에서 모든 대체 모델을 차단한 경우 Groq Console의 모델 권한 설정을 조정해야 합니다.

Groq 연결을 앱과 같은 키/모델 설정으로 확인하려면 서버가 실행되는 네트워크 환경에서 `python3 diagnose_groq.py`를 실행합니다. 진단은 채팅 요청만 보내며 키 값을 출력하거나 데이터를 저장하지 않습니다.

## 브라우저 E2E 테스트

Playwright는 실제 사용자 화면에서 채팅 입력, AI 응답 표시, 작업 후 화면 갱신을 검증합니다. 외부 Supabase/Groq 서비스 대신 API 응답을 테스트 안에서 모의해 테스트 계정이나 실제 지출 데이터를 변경하지 않습니다.

```sh
npm install
npx playwright install chromium
npm run test:e2e
```

Groq 실제 API의 tool-call smoke test는 서버 키를 현재 셸 환경으로 내보낸 뒤 실행합니다. 이 테스트는 지출을 DB에 저장하지 않고 Groq 응답의 tool-call만 확인합니다.

```sh
set -a
. ./.env
set +a
E2E_LIVE_GROQ=1 npm run test:groq-live
```

운영 요청·응답 상태, Groq/tool-call 단계와 실패 원인은 `logs/application.jsonl`에 기록됩니다. E2E 결과는 `logs/playwright-results.json`, Groq smoke 결과는 `logs/groq-playwright-results.json`, 브라우저 오류는 `logs/browser-e2e.jsonl`에 남고 실패한 실행에는 trace·스크린샷·동영상이 `test-results/`에 저장됩니다. 인증 키와 요청 본문은 로그에 기록하지 않습니다.


## 직접 수정하고 재배포하기

이 저장소의 `render.yaml`은 Render 웹 서비스를 정의합니다. 배포할 때는 먼저 Supabase SQL Editor에서 최신 [`supabase_schema.sql`](supabase_schema.sql)을 실행한 뒤 변경 사항을 배포 브랜치(`main`)에 push하세요. Render 자동 배포가 시작되고 `/healthz`가 `200`을 반환하는지 확인합니다.

1. Supabase SQL Editor에서 최신 [`supabase_schema.sql`](supabase_schema.sql)을 실행합니다. 기존 서비스 DB에도 그대로 다시 실행할 수 있고, 새 관리자 신청 테이블과 세션 메타데이터 컬럼이 추가됩니다.
2. 저장소를 GitHub에 올리고 Render에서 **New → Blueprint**로 저장소를 연결합니다. 기존 서비스가 있다면 해당 서비스의 저장소와 `render.yaml` 설정을 확인하세요.
3. Render 환경 변수 `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `GROQ_API_KEY`를 설정합니다. 서비스 키는 브라우저 코드나 공개 저장소에 넣지 마세요.
4. 변경 사항을 저장소의 배포 브랜치(`main`)에 push하면 Render 자동 배포가 시작됩니다. 수동 배포는 Render 대시보드에서 **Manual Deploy → Deploy latest commit**을 선택하면 됩니다. `/healthz`가 `200`을 반환하는지 확인합니다.
5. 다음 수정부터는 이 저장소에서 파일을 편집하고 로컬 검증 후 같은 브랜치에 push하면 됩니다. 로컬 실행은 `python3 server.py`, 브라우저·회귀 검증은 `npm run test:e2e` 및 `python3 -m unittest discover -s tests`입니다.
