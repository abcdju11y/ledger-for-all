const { test, expect } = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');
const logFile = path.resolve(__dirname, '../../logs/browser-e2e.jsonl');

function writeTestLog(event, fields = {}) {
  fs.appendFileSync(logFile, `${JSON.stringify({ timestamp: new Date().toISOString(), event, ...fields })}\n`);
}

const appState = {
  user: { id: 1, username: 'test-user', name: '테스트', gender: 'female', xp: 0, points: 5000, farm_level: 1, house_level: 1, country: 'KR', age_group: '30-44', occupation: 'employee', currency: 'KRW' },
  settings: { quest: '첫 지출 기록하기', quest_done: false, outfit: 0, house: 0, has_api_key: true },
  expenses: [],
  month: [],
  settlements: [{ settlement_date: '2026-12-06', allowance: 27900, spent: 0, points_earned: 27900, benchmark_available: true }],
  config: {
    quest_xp: 60, entry_xp: 10, under_budget_xp: 40, level_xp: 500,
    categories: ['식비', '교통', '주거', '쇼핑', '여가', '기타'],
    outfits: ['초록 옷', '바다 옷', '노을 망토', '보라 마법사'],
    houses: ['숲속 오두막', '바닷가 집', '분홍 저택', '황금 성채'],
  },
};

test.beforeEach(async ({ page }, testInfo) => {
  const pageState = JSON.parse(JSON.stringify(appState));
  if (['admin can grant points to a selected user','logout clears prior role DOM and next login starts at the village','ranking uses one number and admin config updates are validated and refreshed'].includes(testInfo.title)) pageState.is_admin = true;
  page.on('console', message => {
    if (message.type() === 'error' || message.type() === 'warning') writeTestLog('browser.console', { type: message.type(), message: message.text().slice(0, 300) });
  });
  page.on('pageerror', error => writeTestLog('browser.page_error', { message: error.message.slice(0, 300) }));
  page.on('requestfailed', request => writeTestLog('browser.request_failed', { method: request.method(), path: new URL(request.url()).pathname, failure: request.failure()?.errorText?.slice(0, 200) }));
  page.on('response', response => {
    if (response.status() >= 400) writeTestLog('browser.http_error', { status: response.status(), path: new URL(response.url()).pathname });
  });
  await page.route('**/api/shutdown', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"ok":true}' }));
  await page.route('http://localhost:8000/__e2e_shell__', route => route.fulfill({ status: 200, contentType: 'text/html', body: '<!doctype html><html><head></head><body></body></html>' }));
  await page.goto('http://localhost:8000/__e2e_shell__');
  const html = fs.readFileSync(path.resolve(__dirname, '../../web/index.html'), 'utf8')
    .replace(/<link rel="stylesheet"[^>]*>/g, '')
    .replace(/<script src="\/app\.js" defer><\/script>/, '');
  await page.setContent(html);
  await page.addStyleTag({ path: path.resolve(__dirname, '../../web/style.css') });
  await page.addStyleTag({ path: path.resolve(__dirname, '../../web/world.css') });
  await page.evaluate(initialState => {
    let expenseRecorded = null;
    window.__adminUsers = [{id:2,username:'neighbor',name:'이웃',role:'user',points:200,country:'KR',age_group:'30-44',gender:'female',occupation:'employee',currency:'KRW'}];
    window.__adminPointRequests = [];
    window.__lastChat = null;
    window.__worldChoices = [];
    window.__chatRequests = [];
    window.__chatPlans = [];
    window.__writeCounts = {};
    window.__writeDelay = 0;
    window.fetch = async (url, options = {}) => {
      if (url === '/api/session') return new Response(JSON.stringify({authenticated:true}), {status:200,headers:{'Content-Type':'application/json'}});
      if (url === '/api/state') {
        const state = JSON.parse(JSON.stringify(initialState));
        if(window.__switchedUser){state.is_admin=false;state.user.username='test1';state.user.name='일반 사용자'}
        if (expenseRecorded) {
          state.expenses = [{ id: 1, ...expenseRecorded, xp: 10, created_at: new Date().toISOString() }];
          state.month = [{ category: expenseRecorded.category, amount: expenseRecorded.amount }];
        }
        return new Response(JSON.stringify(state), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      if (url === '/api/expense') { window.__writeCounts.expense=(window.__writeCounts.expense||0)+1; if(window.__writeDelay)await new Promise(resolve=>setTimeout(resolve,window.__writeDelay)); expenseRecorded=JSON.parse(options.body); return new Response(JSON.stringify({ok:true}),{status:200,headers:{'Content-Type':'application/json'}}); }
      if (url === '/api/quest') { window.__writeCounts.quest=(window.__writeCounts.quest||0)+1; if(window.__writeDelay)await new Promise(resolve=>setTimeout(resolve,window.__writeDelay)); initialState.settings.quest_done=true; return new Response(JSON.stringify({ok:true}),{status:200,headers:{'Content-Type':'application/json'}}); }
      if (url === '/api/login') { window.__switchedUser=true; return new Response(JSON.stringify({ok:true}),{status:200,headers:{'Content-Type':'application/json'}}); }
      if (url === '/api/logout') return new Response(JSON.stringify({ok:true}),{status:200,headers:{'Content-Type':'application/json'}});
      if (url === '/api/config') { Object.assign(initialState.config,JSON.parse(options.body)); return new Response(JSON.stringify({ok:true}),{status:200,headers:{'Content-Type':'application/json'}}); }
      if (url === '/api/budget') return new Response(JSON.stringify({ daily_budget: {
        amount: 30, daily_categories: { food: 20, transport: 0, housing: 10, shopping: 0, leisure: 0 },
        source: 'KOSIS', source_url: 'https://kosis.kr/statHtml/statHtml.do', year: 2025,
        income_scope: '국가 전체 가구 통계', scope_label: '전체 공식 통계 값',
      } }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      if (url === '/api/world-choice') {
        const selection = JSON.parse(options.body);
        window.__worldChoices.push(selection);
        const key=`${selection.kind}_choices`, choices=initialState.settings[key]||{};
        if(selection.kind==='house'&&['room','pet'].includes(selection.category)){const plural=selection.category==='room'?'rooms':'pets';choices[plural]=[...(choices[plural]||(choices[selection.category]?[choices[selection.category]]:[])),selection.choice];choices[selection.category]=selection.choice;}else choices[selection.category]=selection.choice;
        initialState.settings[key]=choices;
        return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      if (url === '/api/admin-data') return new Response(JSON.stringify({requests:[],sessions:[],users:window.__adminUsers}), {status:200,headers:{'Content-Type':'application/json'}});
      if (url === '/api/admin-points') {
        const grant=JSON.parse(options.body);window.__adminPointRequests.push(grant);
        const user=window.__adminUsers.find(item=>item.id===grant.user_id);
        if(!user)return new Response(JSON.stringify({error:'사용자 계정을 찾을 수 없습니다.'}),{status:404});
        user.points+=grant.amount;
        return new Response(JSON.stringify({ok:true,user_id:user.id,points:user.points,granted:grant.amount}),{status:200,headers:{'Content-Type':'application/json'}});
      }
      if (url === '/api/chat') {
        window.__lastChat = JSON.parse(options.body);
        window.__chatRequests.push(window.__lastChat);
        const request = window.__lastChat.messages.at(-1).content;
        const plan = window.__chatPlans.shift();
        if (plan?.delayMs) await new Promise(resolve => setTimeout(resolve, plan.delayMs));
        if (plan?.kind === 'network') throw new TypeError('Failed to fetch');
        if (plan?.kind === 'timeout') throw new DOMException('The operation was aborted', 'AbortError');
        if (plan?.kind === 'invalid-json') return new Response('not-json', { status: 200, headers: { 'Content-Type': 'application/json' } });
        if (plan?.kind === 'empty') return new Response(JSON.stringify({ answer: '  ', actions: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
        if (plan?.kind === 'http') return new Response(JSON.stringify({ error: 'AI 도우미가 잠시 응답하지 않아요.' }), { status: 503, headers: { 'Content-Type': 'application/json' } });
        if (request === '지출 10000원 추가해줘.' || request === '지출 1000원 추가해줘.') {
          expenseRecorded = { description: '지출', amount: Number(request.match(/\d+/)[0]), category: 'other' };
        }
        const answer = plan?.answer ?? (request === '지출 10000원 추가해줘.'
          ? '지출 10,000원을 기타 항목으로 기록했어요.'
          : request === '지출 1000원 추가해줘.'
            ? '지출 1,000원을 기타 항목으로 기록했어요.'
            : request === '오늘 날씨를 알려줘.'
              ? '오늘 날씨를 확인해 드릴게요.'
              : request === '추가 됐니?'
                ? '네, 지출이 추가됐어요.'
                : request === '야!!!!'
                  ? '네, 듣고 있어요.'
                  : '요청을 처리했어요.');
        return new Response(JSON.stringify({
          answer,
          actions: expenseRecorded && request.startsWith('지출 ') ? [{ message: '지출 기록 완료', xp: 10, refresh: true }] : [],
        }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      throw new Error(`Unexpected request: ${url}`);
    };
  }, pageState);
  await page.addScriptTag({ path: path.resolve(__dirname, '../../web/app.js') });
});

test('login is the first screen and signup opens from its lower button', async ({page}) => {
  await page.evaluate(() => { document.querySelector('#auth-panel').hidden = false; document.querySelector('#game-shell').hidden = true; });
  await expect(page.locator('.auth-intro')).toContainText('지출 기록');
  await expect(page.locator('#auth-title')).toHaveText('다시 오신 걸 환영해요');
  await expect(page.locator('#auth-submit')).toHaveText('로그인');
  await expect(page.locator('#signup-fields')).toBeHidden();
  await expect(page.locator('input[name="pin"]')).toHaveAttribute('type','password');
  await page.locator('input[name="username"]').fill('bad name');
  expect(await page.locator('input[name="username"]').evaluate(el=>el.validity.patternMismatch)).toBe(true);
  await page.locator('#auth-toggle').click();
  await expect(page.locator('#signup-fields')).toBeVisible();
  await expect(page.locator('#auth-submit')).toHaveText('계정 만들기');
});

test('first-spending quest stays locked until an expense is saved and only completes once', async ({page}) => {
  await expect(page.locator('#quest-button')).toBeDisabled();
  await expect(page.locator('#quest-button')).toContainText('첫 지출을 기록');
  await page.locator('[data-page="spending"]').click();
  await page.locator('[data-page="home"]').click();
  await page.locator('[data-page="spending"]').click();
  await page.locator('#description').fill('점심'); await page.locator('#amount').fill('5000');
  await page.locator('#expense-form button[type="submit"]').click();
  await expect(page.locator('#quest-button')).toBeEnabled();
  await page.locator('[data-page="home"]').click();
  await page.locator('#quest-button').click();
  await expect(page.locator('#quest-button')).toBeDisabled();
  expect(await page.evaluate(()=>window.__writeCounts.quest)).toBe(1);
});

test('chat arrows edit text and the brand returns from spending to the village', async ({page}) => {
  await page.locator('[data-page="spending"]').click();
  await page.locator('.brand').click();
  await expect(page.locator('#page-home')).toHaveClass(/active/);
  await page.locator('#chat-input').fill('abc');
  await page.locator('#chat-input').press('ArrowLeft');
  await expect(page.locator('#chat-input')).toHaveValue('abc');
  const before=await page.locator('#outdoor-character').evaluate(el=>el.style.left);
  await page.locator('#chat-input').press('ArrowRight');
  expect(await page.locator('#outdoor-character').evaluate(el=>el.style.left)).toBe(before);
});

test('mobile onboarding and expansion dialog fit a 375px viewport', async ({page}) => {
  await page.setViewportSize({width:375,height:812});
  await page.locator('[data-upgrade="house"]').click();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await page.locator('#expansion-dialog').evaluate(el=>el.close());
  await page.evaluate(()=>{document.querySelector('#game-shell').hidden=true;document.querySelector('#auth-panel').hidden=false;window.scrollTo(0,0)});
  await expect(page.locator('#auth-submit')).toBeInViewport();
  await expect(page.locator('#auth-toggle')).toBeInViewport();
});

test('AI chat records a generic 10,000 won expense and refreshes app state', async ({ page }) => {
  await expect(page.locator('#game-shell')).toBeVisible();
  await expect(page.locator('[data-page="ai"]')).toHaveCount(0);
  await expect(page.locator('#page-home #chat-form')).toBeVisible();
  await expect(page.locator('.assistant-portrait')).toBeVisible();
  await expect(page.locator('.assistant-sprite')).toBeVisible();
  await expect(page.locator('.assistant-sprite')).toHaveAttribute('aria-label', '모두의 AI 도우미 캐릭터');
  expect(await page.locator('.assistant-sprite path').count()).toBeGreaterThan(0);
  expect(await page.locator('.assistant-sprite').evaluate(svg => svg.getBoundingClientRect().width)).toBeGreaterThan(0);
  expect(await page.locator('#settlement-list').evaluate(el => Boolean(el.compareDocumentPosition(document.querySelector('.home-chat')) & Node.DOCUMENT_POSITION_PRECEDING))).toBe(true);
  await expect(page.locator('#chat-log .bubble')).toHaveCount(0);
  await expect(page.locator('.home-chat')).not.toContainText('무엇을 도와드릴까요?');
  await expect(page.locator('#api-key')).toHaveCount(0);
  await expect(page.locator('#daily-budget')).toContainText('[ 공식 통계 값 ]');
  await expect(page.locator('#daily-card #chat-form')).toBeVisible();
  await page.locator('#chat-input').fill('지출 10000원 추가해줘.');
  await page.locator('#chat-form button[type="submit"]').click();

  await expect.poll(() => page.evaluate(() => window.__lastChat?.messages?.at(-1)?.content)).toBe('지출 10000원 추가해줘.');
  await expect(page.locator('#chat-log')).toContainText('지출 10,000원을 기타 항목으로 기록했어요.');
  await expect(page.locator('#chat-log')).toContainText('지출 10000원 추가해줘.');
  await expect(page.locator('#chat-input')).toBeEnabled();

  await page.locator('[data-page="spending"]').click();
  await expect(page.locator('#expense-list')).toContainText('지출');
  await expect(page.locator('#expense-list')).toContainText('기타');
  await expect(page.locator('#total-spent')).toContainText('10,000');
  await expect(page.locator('#expense-list')).not.toContainText('Invalid Date');
});

test('chat keeps replying across a weather question, an expense tool call, and follow-up messages', async ({ page }) => {
  await expect(page.locator('#game-shell')).toBeVisible();
  const messages = [
    ['오늘 날씨를 알려줘.', '오늘 날씨를 확인해 드릴게요.'],
    ['지출 1000원 추가해줘.', '지출 1,000원을 기타 항목으로 기록했어요.'],
    ['추가 됐니?', '네, 지출이 추가됐어요.'],
    ['야!!!!', '네, 듣고 있어요.'],
  ];
  for (const [request, answer] of messages) {
    await page.locator('#chat-input').fill(request);
    if (request === '야!!!!') await page.locator('#chat-input').press('Enter');
    else await page.locator('#chat-form button[type="submit"]').click();
    await expect(page.locator('#chat-log .bubble.user').last()).toHaveText(request);
    await expect(page.locator('#chat-log .bubble.assistant').last()).toHaveText(answer);
    await expect(page.locator('#chat-input')).toBeEnabled();
    await expect(page.locator('.typing-indicator')).toHaveCount(0);
  }
  await expect(page.locator('#chat-log .bubble.assistant')).toHaveCount(4);
  await page.locator('[data-page="spending"]').click();
  await expect(page.locator('#expense-list')).toContainText('기타');
  await expect(page.locator('#total-spent')).toContainText('1,000');
  const history = await page.evaluate(() => window.__chatRequests.at(-1).messages.map(message => message.role));
  expect(history).toEqual(['user', 'assistant', 'user', 'assistant', 'user', 'assistant', 'user']);
});

test('chat shows an animated typing indicator while it waits for a response', async ({ page }) => {
  await page.evaluate(() => window.__chatPlans.push({ delayMs: 1500, answer: '응답 대기 테스트를 마쳤어요.' }));
  await page.locator('#chat-input').fill('잠시 기다려줘.');
  await page.locator('#chat-form button[type="submit"]').click();
  const indicator = page.locator('.typing-indicator');
  await expect(indicator).toBeVisible();
  await expect(indicator.locator('span')).toHaveCount(3);
  await expect(indicator.locator('span').first()).toHaveCSS('animation-name', 'assistant-typing');
  await expect(page.locator('#chat-log .bubble.assistant').last()).toHaveText('응답 대기 테스트를 마쳤어요.');
  await expect(indicator).toHaveCount(0);
});

test('chat renders clear assistant messages for HTTP, network, timeout, malformed, and empty responses', async ({ page }) => {
  const failures = [
    { plan: { kind: 'http' }, expected: 'AI 도우미가 잠시 응답하지 않아요.' },
    { plan: { kind: 'network' }, expected: '연결이 원활하지 않아요.' },
    { plan: { kind: 'timeout' }, expected: '응답 시간이 길어지고 있어요.' },
    { plan: { kind: 'invalid-json' }, expected: '서버 응답을 확인하지 못했어요.' },
    { plan: { kind: 'empty' }, expected: 'AI 응답이 비어 있어요.' },
  ];
  for (let index = 0; index < failures.length; index++) {
    const { plan, expected } = failures[index];
    await page.evaluate(value => window.__chatPlans.push(value), plan);
    await page.locator('#chat-input').fill(`오류 처리 ${index + 1}`);
    await page.locator('#chat-form button[type="submit"]').click();
    await expect(page.locator('#chat-log .bubble.assistant').last()).toContainText(expected);
    await expect(page.locator('#chat-input')).toBeEnabled();
    await expect(page.locator('.typing-indicator')).toHaveCount(0);
  }
  await expect(page.locator('#chat-log .bubble.assistant')).toHaveCount(failures.length);
});

test('spending navigation loads its SVG image asset without a broken-image placeholder', async ({ page }) => {
  const button = page.locator('[data-page="spending"]');
  await expect(button).toHaveAccessibleName('지출 기록');
  const icon = button.locator('img.nav-icon');
  await expect(icon).toBeVisible();
  await expect(icon).toHaveAttribute('src', '/assets/expense-journal.svg');
  const assetResponse = await page.request.get('http://localhost:8000/assets/expense-journal.svg');
  expect(assetResponse.status()).toBe(200);
  expect(assetResponse.headers()['cache-control']).toBe('no-cache');
  await expect.poll(() => icon.evaluate(image => image.complete && image.naturalWidth > 0 && image.naturalHeight > 0)).toBe(true);
  expect(await icon.evaluate(image => image.getBoundingClientRect().width)).toBeGreaterThan(0);
  const imageHealth = await page.locator('img').evaluateAll(images => images.map(image => ({
    src: image.getAttribute('src'), complete: image.complete,
    naturalWidth: image.naturalWidth, naturalHeight: image.naturalHeight,
  })));
  expect(imageHealth).toEqual([{ src: '/assets/expense-journal.svg', complete: true, naturalWidth: 24, naturalHeight: 24 }]);
  await button.click();
  expect(await icon.evaluate(image => getComputedStyle(image).filter)).not.toBe('none');
});

test('write controls prevent repeat submissions while a request is pending', async ({page}) => {
  await page.evaluate(()=>window.__writeDelay=700);
  await page.locator('[data-page="spending"]').click();
  await page.locator('#description').fill('점심'); await page.locator('#amount').fill('5000');
  const submit=page.locator('#expense-form button[type="submit"]');
  await submit.click();
  await expect(submit).toBeDisabled();
  await submit.evaluate(button=>button.click());
  await expect.poll(()=>page.evaluate(()=>window.__writeCounts.expense)).toBe(1);
  await expect(submit).toBeEnabled();
});

test('logout clears prior role DOM and next login starts at the village', async ({page}) => {
  await page.locator('[data-page="admin"]').click();
  await page.locator('[data-admin-tab="users"]').click();
  await expect(page.locator('#admin-users')).toContainText('neighbor');
  await page.locator('#logout').click();
  await expect(page.locator('#game-shell')).toBeHidden();
  await expect(page.locator('#admin-users')).toBeEmpty();
  await expect(page.locator('#auth-panel')).toBeVisible();
  await expect(page.locator('#auth-submit')).toHaveText('로그인');
  await page.locator('input[name="username"]').fill('test1');
  await page.locator('input[name="pin"]').fill('12345');
  await page.locator('#auth-form button[type="submit"]').click();
  await expect(page.locator('#game-shell')).toBeVisible();
  await expect(page.locator('#page-home')).toHaveClass(/active/);
  await expect(page.locator('#admin-nav')).toBeHidden();
  await expect(page.locator('#player-name')).toHaveText('일반 사용자');
});

test('ranking uses one number and admin config updates are validated and refreshed', async ({page}) => {
  await page.locator('[data-page="admin"]').click();
  await page.locator('[data-admin-tab="settings"]').click();
  await page.locator('#reward-settings [data-config="quest_xp"]').fill('80');
  await page.locator('#reward-settings [data-config="quest_xp"]').dispatchEvent('change');
  await expect(page.locator('#reward-settings [data-config="quest_xp"]')).toHaveValue('80');
  expect(await page.locator('#ranking-list li').first().innerText()).not.toMatch(/^1\. 1\./);
});

test('room and pet purchases accumulate and room doors open on approach', async ({page}) => {
  for (const choice of ['📚 책방 추가','🛏️ 침실 추가']) {
    await page.locator('[data-upgrade="house"]').click();
    await page.locator(`[data-choice="${choice.slice(choice.indexOf(' ')+1)}"]`).click();
  }
  for (const choice of ['🐱 고양이','🐶 강아지']) {
    await page.locator('[data-upgrade="house"]').click();
    await page.locator(`[data-choice="${choice.slice(choice.indexOf(' ')+1)}"]`).click();
  }
  await expect(page.locator('#room-pet svg[aria-label="고양이 그림"]')).toHaveCount(1);
  await expect(page.locator('#room-pet svg[aria-label="강아지 그림"]')).toHaveCount(1);
  await expect(page.locator('#room-doors .room-portal')).toHaveCount(2);
  await page.locator('#house-entry').click();
  await expect(page.locator('#house-interior')).toBeVisible();
  await page.locator('#room-doors [data-room-index="0"]').click();
  await expect(page.locator('#house-interior')).toHaveAttribute('data-room-theme','책방 추가');
  await page.locator('#room-doors [data-room-index="-1"]').click();
  await expect(page.locator('#house-interior')).toHaveAttribute('data-room-theme','living');
  const target=await page.locator('#room-doors [data-room-index="1"]').evaluate(door=>{const scene=document.querySelector('#house-interior'),hero=document.querySelector('#indoor-character'),r=door.getBoundingClientRect(),s=scene.getBoundingClientRect();return {x:(r.left+r.width/2-s.left-hero.offsetWidth/2)/scene.clientWidth*100,y:(scene.clientHeight-(r.top+r.height/2-s.top)-hero.offsetHeight/2)/scene.clientHeight*100}});
  let x=48,y=16;
  for(let i=0;i<20&&Math.abs(x-target.x)>3.5;i++){const d=x<target.x?'ArrowRight':'ArrowLeft';await page.keyboard.press(d);x+=d==='ArrowRight'?4:-4}
  for(let i=0;i<20&&Math.abs(y-target.y)>3.5;i++){const d=y<target.y?'ArrowUp':'ArrowDown';await page.keyboard.press(d);y+=d==='ArrowUp'?4:-4}
  await expect(page.locator('#house-interior')).toHaveAttribute('data-room-theme','침실 추가');
  const themeBackground=await page.locator('#house-interior').evaluate(el=>getComputedStyle(el).backgroundImage);
  expect(themeBackground).toContain('linear-gradient');
});

test('farm and house expansion menus offer the requested choices and render images at desktop and mobile sizes', async ({ page }) => {
  await expect(page.locator('#settlement-list')).toContainText('하루 예산 ₩27,900 − 지출 ₩0');
  await page.locator('[data-upgrade="farm"]').click();
  await expect(page.locator('#expansion-dialog')).toBeVisible();
  await expect(page.locator('#expansion-options')).toContainText('지역 선택');
  for (const label of ['에메랄드 숲','별빛 해변','모래 사막','벚꽃 언덕','당근밭','딸기밭','옥수수밭','꽃밭','알파카','양','염소','소','돼지','오리','닭']) await expect(page.locator('#expansion-options')).toContainText(label);
  await page.locator('[data-choice="별빛 해변"]').click();
  await expect.poll(() => page.evaluate(() => window.__worldChoices[0]?.choice)).toBe('별빛 해변');
  await expect(page.locator('#outdoor-world')).toHaveAttribute('data-region', '별빛 해변');
  const beachBackground = await page.locator('#outdoor-world').evaluate(el => getComputedStyle(el).backgroundImage);
  expect(beachBackground).toContain('rgb(167, 229, 242)');
  const regionBackgrounds = new Set([beachBackground]);
  for (const region of ['모래 사막','벚꽃 언덕','에메랄드 숲']) {
    await page.locator('[data-upgrade="farm"]').click();
    await page.locator(`[data-choice="${region}"]`).click();
    await expect(page.locator('#outdoor-world')).toHaveAttribute('data-region',region);
    regionBackgrounds.add(await page.locator('#outdoor-world').evaluate(el=>getComputedStyle(el).backgroundImage));
  }
  expect(regionBackgrounds.size).toBe(4);
  await expect(page.locator('#expansion-dialog')).toBeHidden();
  await page.locator('[data-upgrade="farm"]').click();
  await page.locator('[data-choice="당근밭"]').click();
  await expect(page.locator('#farm-crops svg')).toHaveAttribute('aria-label','당근밭 농작물 밭 그림');
  await page.locator('[data-upgrade="farm"]').click();
  await page.locator('[data-choice="딸기밭"]').click();
  await expect(page.locator('#farm-crops svg')).toHaveAttribute('aria-label','딸기밭 농작물 밭 그림');
  for(const animal of ['알파카','양','염소','소','돼지','오리','닭']){await page.locator('[data-upgrade="farm"]').click();await page.locator(`[data-choice="${animal}"]`).click();await expect(page.locator('#farm-animal svg')).toHaveAttribute('aria-label',`${animal}가 있는 농장`);await expect(page.locator('#farm-animal')).toBeVisible()}
  await expect(page.locator('#outdoor-world')).toHaveAttribute('data-region', '에메랄드 숲');
  await page.locator('[data-upgrade="house"]').click();
  await expect(page.locator('.wood-plank-icon')).toBeVisible();
  await page.screenshot({ path: path.resolve(__dirname, '../../test-results/visual-house-expansion.png'), fullPage: true });
  for (const label of ['포근한 원목','침실 추가','강아지','고양이']) await expect(page.locator('#expansion-options')).toContainText(label);
  await expect(page.locator('#expansion-options .pet-art')).toHaveCount(2);
  await expect(page.locator('.assistant-caption')).toHaveText('모두의 AI 도우미');
  await page.locator('#expansion-dialog form button').click();
  await page.locator('[data-upgrade="house"]').click();
  await page.locator('[data-choice="강아지"]').click();
  await expect(page.locator('#room-pet svg[aria-label="강아지 그림"]')).toHaveCount(1);
  await page.locator('[data-upgrade="house"]').click();
  await page.locator('[data-choice="벚꽃 파스텔"]').click();
  await expect(page.locator('#house-interior')).toHaveAttribute('data-style', '벚꽃 파스텔');
  await page.locator('[data-upgrade="house"]').click();
  await page.locator('[data-choice="책방 추가"]').click();
  await expect(page.locator('#room-feature')).toBeHidden();
  await page.locator('[data-upgrade="house"]').click();
  await expect(page.locator('[data-choice="책방 추가"]')).toHaveClass(/selected/);
  await page.keyboard.press('Escape');
  await page.locator('[data-upgrade="house"]').click();
  await page.locator('[data-choice="고양이"]').click();
  await expect(page.locator('#room-pet svg[aria-label="강아지 그림"]')).toHaveCount(1);
  await expect(page.locator('#room-pet svg[aria-label="고양이 그림"]')).toHaveCount(1);
  await expect(page.locator('#room-feature')).toBeHidden();
  const images = await page.locator('img').evaluateAll(nodes => nodes.map(img => ({src: img.currentSrc, complete: img.complete, width: img.naturalWidth, height: img.naturalHeight})));
  expect(images.length).toBeGreaterThan(0);
  expect(images.every(image => image.complete && image.width > 0 && image.height > 0)).toBe(true);
  await page.screenshot({ path: path.resolve(__dirname, '../../test-results/visual-desktop.png'), fullPage: true });
  await page.locator('[data-page="spending"]').click();
  await page.screenshot({ path: path.resolve(__dirname, '../../test-results/visual-spending-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator('[data-page="spending"] img.nav-icon')).toBeVisible();
  const mobileImages = await page.locator('img').evaluateAll(nodes => nodes.map(img => ({complete: img.complete, width: img.naturalWidth, height: img.naturalHeight})));
  expect(mobileImages.length).toBeGreaterThan(0);
  expect(mobileImages.every(image => image.complete && image.width > 0 && image.height > 0)).toBe(true);
  await page.screenshot({ path: path.resolve(__dirname, '../../test-results/visual-spending-mobile.png'), fullPage: true });
  await page.locator('[data-page="home"]').click();
  const mobileFarmBoxes=await page.evaluate(()=>{
    const rect=id=>{const r=document.querySelector(id).getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom}};
    return {patch:rect('#farm-patch'),hero:rect('#outdoor-character'),pen:rect('#animal-pen'),field:rect('.field-frame')};
  });
  expect(mobileFarmBoxes.hero.right<=mobileFarmBoxes.patch.left||mobileFarmBoxes.hero.left>=mobileFarmBoxes.patch.right||mobileFarmBoxes.hero.bottom<=mobileFarmBoxes.patch.top||mobileFarmBoxes.hero.top>=mobileFarmBoxes.patch.bottom,JSON.stringify(mobileFarmBoxes)).toBe(true);
  expect(mobileFarmBoxes.pen.left).toBeGreaterThan(mobileFarmBoxes.field.left);
  expect(mobileFarmBoxes.pen.right).toBeGreaterThan(mobileFarmBoxes.field.right);
  await page.screenshot({ path: path.resolve(__dirname, '../../test-results/visual-mobile.png'), fullPage: true });
});

test('closing the app page sends exactly one local server shutdown beacon', async ({ page }) => {
  const count = await page.evaluate(() => {
    window.__shutdownBeacons = [];
    navigator.sendBeacon = (url, body) => { window.__shutdownBeacons.push({ url, bodyType: body?.type }); return true; };
    window.dispatchEvent(new Event('pagehide'));
    window.dispatchEvent(new Event('beforeunload'));
    return window.__shutdownBeacons.length;
  });
  expect(count).toBe(1);
  expect(await page.evaluate(() => window.__shutdownBeacons[0].url)).toBe('/api/shutdown');
});

test('regular players cannot see admin settings and can walk into and out of the house', async ({ page }) => {
  await expect(page.locator('#game-shell')).toBeVisible();
  await expect(page.locator('#admin-nav')).toBeHidden();
  await expect(page.locator('#page-admin')).toBeHidden();

  for (let i = 0; i < 8; i++) await page.locator('.move-controls:not(.indoor-controls) [data-move="right"]').click();
  await expect(page.locator('#house-interior')).toBeVisible();
  await expect(page.locator('#house-interior')).toHaveAttribute('aria-label', '나무 벽과 탁자, 벽난로가 있는 집 안');
  expect((await page.locator('#house-interior').boundingBox()).height).toBeGreaterThanOrEqual(350);
  await expect(page.locator('#house-interior .room-table')).toHaveCount(1);
  await expect(page.locator('#house-interior .room-fireplace')).toBeVisible();
  await page.screenshot({ path: path.resolve(__dirname, '../../test-results/visual-interior-wood.png'), fullPage: true });
  await expect(page.locator('#room-exit-door')).toBeVisible();
  await expect(page.locator('#room-exit-door')).toBeInViewport();
  await expect(page.locator('#house-interior .room-bed')).toHaveCount(0);
  await expect(page.locator('#outdoor-world')).toBeHidden();
  await page.setViewportSize({width:390,height:844});
  const exitSteps=await page.locator('#house-interior').evaluate(scene=>{
    const frame=scene.querySelector('.room-exit-frame'),hero=scene.querySelector('#indoor-character');
    const targetX=(frame.offsetLeft+frame.offsetWidth/2-hero.offsetWidth/2)/scene.clientWidth*100;
    const targetY=(scene.clientHeight-frame.offsetTop-frame.offsetHeight/2-hero.offsetHeight/2)/scene.clientHeight*100;
    return {horizontal:Math.round((47-targetX)/4),vertical:Math.round((targetY-15)/4)};
  });
  if(exitSteps.vertical>0)for(let step=0;step<exitSteps.vertical;step++)await page.keyboard.press('ArrowUp');
  if(exitSteps.vertical<0)for(let step=0;step>exitSteps.vertical;step--)await page.keyboard.press('ArrowDown');
  for(let step=1;step<exitSteps.horizontal;step++)await page.keyboard.press('ArrowLeft');
  await expect(page.locator('#house-interior')).toBeVisible();
  await page.keyboard.press('ArrowLeft');
  await expect(page.locator('#house-interior')).toBeHidden();
  await expect(page.locator('#outdoor-world')).toBeVisible();
  await page.locator('#house-entry').click();
  await expect(page.locator('#house-interior')).toBeVisible();
  await page.locator('#leave-house').click();
  await expect(page.locator('#house-interior')).toBeHidden();
  await expect(page.locator('#outdoor-world')).toBeVisible();
  await expect(page.locator('.move-controls.indoor-controls')).toBeHidden();
  for (const key of ['ArrowUp', 'ArrowLeft', 'ArrowDown', 'ArrowRight']) await page.keyboard.press(key);
  await expect(page.locator('#house-interior')).toBeHidden();
  await expect(page.locator('#outdoor-world')).toBeVisible();
  await page.keyboard.press('ArrowUp');
  await page.keyboard.press('ArrowUp');
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowLeft');
  await expect(page.locator('#house-interior')).toBeHidden();
  await page.locator('#house-entry').click();
  await expect(page.locator('#house-interior')).toBeVisible();
  await page.locator('#room-exit-door').click();
  await expect(page.locator('#outdoor-world')).toBeVisible();
  await expect(page.locator('.move-controls.indoor-controls')).toBeHidden();
});

test('admin can grant points to a selected user', async ({page}) => {
  await expect(page.locator('#admin-nav')).toBeVisible();
  await page.locator('#admin-nav').click();
  await page.locator('[data-admin-tab="users"]').click();
  await expect(page.locator('#admin-users')).toContainText('neighbor · 이웃');
  const form=page.locator('.admin-points-form[data-user-id="2"]');
  await page.screenshot({path:path.resolve(__dirname,'../../test-results/admin-point-assignment.png'),fullPage:true});
  await form.locator('input[name="amount"]').fill('100000');
  await form.getByRole('button',{name:'포인트 지급'}).click();
  await expect.poll(()=>page.evaluate(()=>window.__adminPointRequests.at(-1)?.amount)).toBe(100000);
  await expect(page.locator('#admin-users')).toContainText('100,200 P');
  await expect(page.locator('#toast')).toContainText('100,000P를 지급했어요');
});

test('signup offers horizontal character cards for gender selection', async ({ page }) => {
  await page.locator('#auth-panel').evaluate(el => { el.hidden = false; });
  await page.locator('#auth-toggle').click();
  await expect(page.locator('.gender-choice')).toHaveCount(2);
  await expect(page.locator('.gender-choice').nth(0)).toContainText('👩‍🌾');
  await expect(page.locator('.gender-choice').nth(1)).toContainText('👨‍🌾');
  await page.locator('.gender-choice').nth(1).click();
  await expect(page.locator('input[name="gender"][value="male"]')).toBeChecked();
  const writingMode = await page.locator('.gender-choice').first().evaluate(el => getComputedStyle(el).writingMode);
  expect(writingMode).toBe('horizontal-tb');
});


test('admin-prefixed signup asks first and submits a pending request only after yes', async ({ page }) => {
  await expect(page.locator('#game-shell')).toBeVisible();
  await page.locator('#game-shell').evaluate(el => { el.hidden = true; });
  await page.locator('#auth-panel').evaluate(el => { el.hidden = false; });
  await page.locator('#auth-toggle').click();
  await page.locator('input[name="username"]').fill('admin-new');
  await page.locator('input[name="pin"]').fill('12345');
  await page.locator('input[name="name"]').fill('관리자 신청자');
  await page.locator('.gender-choice').first().click();
  await page.locator('#auth-form button[type="submit"]').click();
  await expect(page.locator('#admin-signup-dialog')).toBeVisible();
  await page.locator('#admin-signup-dialog [data-answer="no"]').click();
  await expect(page.locator('#admin-signup-dialog')).toBeHidden();
  await page.evaluate(() => {
    const oldFetch = window.fetch;
    window.__authRequest = null;
    window.fetch = async (url, options = {}) => {
      if (url === '/api/signup') { window.__authRequest = JSON.parse(options.body); return new Response(JSON.stringify({ok:true,request_pending:true}), {status:200}); }
      return oldFetch(url, options);
    };
  });
  await page.locator('#auth-form button[type="submit"]').click();
  await page.locator('#admin-signup-dialog [data-answer="yes"]').click();
  await expect.poll(() => page.evaluate(() => window.__authRequest?.request_admin)).toBe(true);
  await expect(page.locator('#game-shell')).toBeHidden();
});
