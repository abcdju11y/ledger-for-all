---
name: budget-e2e-test
description: "Test and repair the 모두의 가계부 app's Groq expense assistant and pinned daily-budget flow using Playwright and Supabase/Postgres tools. Use for end-to-end checks on the local app."
---

# 모두의 가계부 AI 연동 및 E2E 점검

Run this workflow when asked to validate or repair the app's Groq assistant, expense recording, or daily budget. Complete independent checks without pausing for routine choices. Continue through diagnosis, safe code fixes, and retesting when possible; report clearly when a missing connection, environment restriction, or required approval blocks a step.

## Safety and configuration

- Work in the current project workspace. The default local URL is `http://localhost:8000`.
- Discover available Playwright MCP and Supabase/Postgres MCP tools before using them. Use the connected tools for browser/database checks when available. Do not claim MCP validation if a local Playwright runner or direct API call was used instead. If a required MCP is absent, use the repository's local tests as a clearly labeled fallback and report the missing MCP.
- Read the Groq key from `GROQ_API_KEY` in the process environment or the project's ignored `.env`. Never put a key in this skill, source code, command output, screenshots, traces, application logs, or the final report. Never print `.env`. Do not replace an existing key unless the user explicitly supplies a replacement in the current task.
- Use a dedicated test account/profile and the connected test database. Never create the test expense under another user's account. Never edit, delete, or overwrite pre-existing rows. Do not run schema changes, broad mutations, `TRUNCATE`, or unqualified `DELETE`/`UPDATE`.
- Before the UI expense test, record the test user's ID and the IDs of their current expenses matching amount 5000. Submit the requested test message once. Afterward, identify the new expense by comparing IDs and verifying user ID, amount, and creation time. Delete only that one captured new row after UI and DB checks pass, using its exact primary key and user ID. If zero or multiple candidate rows appear, do not delete anything; retain evidence and report the ambiguity. Never delete a pre-test ID.
- Do not store or log full chat contents, API keys, auth cookies, PINs, or request headers. Log event names, timestamps, route/status, model, tool names, row IDs, and redacted error codes/details sufficient to diagnose failures.

## Workflow

### 1. Inspect and start the app

1. Read project guidance (`AGENTS.md`), current `.env` variable names without revealing values, package scripts, schema, and existing tests/logging.
2. Check whether port 8000 is already serving this project. If not, start the app in the background using the documented project command. Do not start a duplicate server or stop a server you did not start.
3. Confirm the database connection and test user's profile. Use the user's saved occupation, gender, and age group; only for an explicitly designated test profile with missing values, use the scenario defaults `사무직`, `여성`, `30대 중반`. Do not update a real profile to make the test pass.

### 2. Check Groq

1. Verify the configured API endpoint, model configuration, request format, and response/tool-call parsing in the server code. Check a current model using Groq's available model endpoint or an actual API response; do not assume a model is still supported.
2. Run the repository's Groq diagnostic or an equivalent minimal request. Require a successful HTTP response and valid parsed response. For expense intent, require a `record_expense` tool call with amount `5000` and the expected safe defaults if description/category are omitted.
3. On failure, record only sanitized status/error code and troubleshoot key presence, DNS/network, model access, request schema, and parsing separately. Change code/config only when evidence identifies a fix; do not log or expose the credential.

### 3. Playwright UI and database expense check

1. Open the local app with Playwright MCP, attach console errors, failed requests, and relevant HTTP statuses to the run log, then sign in with the dedicated test account.
2. Capture the test user's pre-test expense IDs before submitting `지출 5000원 추가해줘.` once in the AI helper.
3. Verify the assistant reports success, the spending list includes the new 5,000원 entry, and the displayed total increases by exactly 5,000원 relative to the captured baseline.
4. Query `public.expenses` through Supabase/Postgres MCP. Verify exactly one new row for the test user has amount 5000 and a creation time after the test began. Inspect `chat_messages` only if the table exists; do not assume its schema or write to it directly.
5. If UI and DB disagree, trace the app route, tool call, insert response, and client refresh path; fix the smallest responsible issue and repeat the check once. Avoid repeated live inserts. If retrying, use the new row ID and maintain a fresh baseline.

### CHECK 3: [평균 하루 예산] statistics check and Groq AI-based budget estimation & pinning

1. Navigate to the **[오늘의 하루 예산]** or **[평균 하루 예산]** section using Playwright MCP.
2. Check whether the UI displays `"공식 통계를 찾지 못했어요"`, `"공식 통계 값을 확인할 수 없어요"`, `"공식 통계 값을 불러오지 못했어요"`, or empty/zero values (`0원`, `NaN`, `-`).
3. If statistics values are missing or fail to load, do not stop at reporting a failure. Modify the app's backend/frontend so it:
   - Reads 국가코드 (nationality), 직업 (occupation/job), 성별 (gender), and 나이(연령대) (age/age group) from the current user/session (`users` table or app state).
   - Calls Groq server-side using `GROQ_API_KEY` and a profile-specific equivalent of: `"[사용자 국적]의 [사용자 직업], [사용자 성별], [사용자 나이]의 하루 평균 지출을 알려줘.(고정비 제외)"`.
   - Parses a positive numeric KRW amount from the response, clearly labels it as an AI estimate (never as an official statistic unless independently sourced/validated), and pins it as **평균 하루 예산** in **[오늘의 하루 예산]**.
   - Persists the estimate in the appropriate user/cohort settings or benchmark storage so it survives reload. Keep the same value pinned for the same profile until an intentional refresh/profile change.
4. Restart the server if code changed. Reconnect with Playwright MCP and verify that the estimated amount appears under **평균 하루 예산**. Reload the page and verify that the same amount remains pinned. Record the displayed label/source and persistence result.
5. Never put an API key in this skill, source code, logs, screenshots, traces, or reports. Read it from `GROQ_API_KEY` in the process environment or ignored `.env`; do not print `.env`. If Groq or the persistence store is unreachable, fix the evidenced local defect and report the exact external blocker rather than fabricating an amount.

### CHECK 4: 그래픽 및 이미지 렌더링 시각 점검

When asked to verify the app's graphics or images, perform this visual audit in addition to DOM checks:

1. Open the app with Playwright MCP, navigate through each visible page/tab, and capture screenshots at desktop and mobile widths. Inspect the screenshots directly; report which graphics render correctly and identify any missing, clipped, placeholder, or malformed image/icon.
2. Enumerate every `<img>` element and verify its resolved `src`, HTTP response, `complete` state, and non-zero `naturalWidth`/`naturalHeight`. Inspect SVGs, icon-font glyphs, CSS `background-image` URLs, and console/network errors too; an element existing in the DOM is not proof it rendered correctly.
3. Trace every failed visual asset to its source path, missing file, invalid markup, font/glyph dependency, or CSS sizing/contrast issue. Replace broken visuals with a checked-in, locally served asset or a browser-native inline SVG/CSS drawing. Do not depend on a missing external icon font.
4. Repeat the same screenshots and asset checks after the fix. Confirm the corrected icon/image is visible and legible in both active and inactive states and at both viewport widths. Save reviewed screenshots and report their paths.
5. If Playwright MCP cannot start, use an available local Playwright browser as a clearly labeled fallback. Do not claim MCP visual verification when only the local runner was used.

### 5. Cleanup and regression checks

1. After successful UI and DB verification, remove only the exact new test expense row captured in step 3. Verify by ID that it is gone and that all pre-test IDs remain. If cleanup cannot be verified, report the row ID and do not broaden the delete.
2. Run the relevant unit tests, JavaScript/Python syntax checks, and Playwright E2E suite requested by the task. Include existing feature regression coverage, not only the new path. Preserve test results, Playwright traces/screenshots, browser diagnostics, and application JSONL logs while ensuring credentials and chat bodies are absent.
3. Recheck the budget after refresh and confirm cleanup did not change existing expenses or the pinned cohort benchmark.

## Final report

Report:

1. Groq connection status, model used, and any code/config changes (never include the key).
2. Playwright UI and database result for the 5,000원 expense, including cleanup status.
3. Daily budget value, cohort/scope/source, persistence-after-refresh result, or the precise blocker.
4. Regression test results, MCP tools actually used, and log/trace paths.
