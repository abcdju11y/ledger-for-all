#!/usr/bin/env python3
"""Check the configured Groq key/model without printing credentials or saving data."""
import sys

import server


def main():
    key=server.os.environ.get('GROQ_API_KEY','')
    if not key:
        print('GROQ_API_KEY가 설정되어 있지 않습니다. .env 또는 호스트 환경 변수를 확인하세요.',file=sys.stderr)
        return 2
    choice,model,error=server.groq_chat_completion(key,[{'role':'user','content':'Reply with OK.'}])
    if error:
        status=error.get('status')
        label=f"HTTP {status}" if status else '연결 실패'
        if error.get('code'): label+=f" / {error['code']}"
        if error.get('cf_ray'): label+=f" / Cloudflare Ray ID {error['cf_ray']}"
        print(f"Groq 진단 실패 ({label}): {error.get('message','상세 오류 없음')}",file=sys.stderr)
        return 1
    calls=choice.get('tool_calls') or []
    print(f'Groq 연결 성공: {model}; tool call 응답 형식 사용 가능 ({len(calls)} calls)')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
