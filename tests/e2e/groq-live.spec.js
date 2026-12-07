const { test, expect } = require('@playwright/test');

test('Groq returns a tool call for a user expense request', async ({ request }) => {
  test.skip(process.env.E2E_LIVE_GROQ !== '1', 'Set E2E_LIVE_GROQ=1 to make a live Groq API request.');
  const key = process.env.GROQ_API_KEY;
  test.skip(!key, 'GROQ_API_KEY must be present in the test process environment.');

  let response;
  try {
    response = await request.post('https://api.groq.com/openai/v1/chat/completions', {
    headers: { Authorization: `Bearer ${key}` },
    data: {
      model: 'openai/gpt-oss-120b',
      temperature: 0,
      max_completion_tokens: 256,
      messages: [
        { role: 'system', content: 'For the user request, call record_expense. If the category and description are omitted, use description 지출 and category other. Do not answer without the tool.' },
        { role: 'user', content: '지출 10000원 추가해줘.' },
      ],
      tools: [{
        type: 'function',
        function: {
          name: 'record_expense',
          description: 'Record a user expense.',
          parameters: {
            type: 'object',
            properties: {
              description: { type: 'string' },
              amount: { type: 'number' },
              category: { type: 'string', enum: ['food', 'transport', 'housing', 'shopping', 'leisure', 'other'] },
            },
            required: ['description', 'amount', 'category'],
            additionalProperties: false,
          },
        },
      }],
      tool_choice: 'required',
      parallel_tool_calls: false,
    },
    timeout: 20_000,
    });
  } catch (error) {
    const code = error.message.match(/EAI_AGAIN|ENOTFOUND|ECONNRESET|ETIMEDOUT/)?.[0] || 'network error';
    throw new Error(`Groq API smoke test could not connect (${code}); credentials were withheld.`);
  }
  const body = await response.text();
  expect(response.ok(), `Groq returned HTTP ${response.status()}: ${body.slice(0, 500)}`).toBeTruthy();
  const result = JSON.parse(body).choices?.[0]?.message?.tool_calls?.[0];
  expect(result?.function?.name).toBe('record_expense');
  const args = JSON.parse(result.function.arguments);
  expect(args.amount).toBe(10000);
  expect(args.category).toBe('other');
  expect(args.description).toBe('지출');
});
