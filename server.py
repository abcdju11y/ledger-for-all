#!/usr/bin/env python3
"""모두의 가계부 web app. Supabase-backed; configure SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY."""
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, urlencode
import errno, hashlib, hmac, ipaddress, json, math, os, secrets, socket, sys, urllib.request, urllib.error
from datetime import date, datetime, timedelta
import logging
import threading
from logging.handlers import RotatingFileHandler
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parent
# Load local secrets without adding a dotenv dependency. Environment variables
# set by the host take precedence over values in the local .env file.
def load_local_env():
    env_file=ROOT/'.env'
    if not env_file.is_file(): return
    for line in env_file.read_text().splitlines():
        line=line.strip()
        if not line or line.startswith('#') or '=' not in line: continue
        name,value=line.split('=',1)
        name=name.strip();value=value.strip().strip('"').strip("'")
        if name and name not in os.environ: os.environ[name]=value

load_local_env()
DEFAULT_CONFIG={'quest_xp':60,'entry_xp':10,'under_budget_xp':40,'level_xp':500,'categories':['식비','교통','주거','쇼핑','여가','기타'],'outfits':['초록 옷','바다 옷','노을 망토','보라 마법사'],'houses':['숲속 오두막','바닷가 집','분홍 저택','황금 성채']}
CATEGORIES=['food','transport','housing','shopping','leisure']
EXPENSE_CATEGORIES=CATEGORIES+['other']
logger=logging.getLogger('pocket_quest')
logger.setLevel(logging.INFO)
if not logger.handlers:
    (ROOT/'logs').mkdir(exist_ok=True)
    _handler=RotatingFileHandler(ROOT/'logs'/'application.jsonl',maxBytes=2_000_000,backupCount=5,encoding='utf-8')
    _handler.setFormatter(logging.Formatter('%(message)s'))
    logger.addHandler(_handler)
    logger.addHandler(logging.StreamHandler())

def log_event(event, **fields):
    logger.info(json.dumps({'timestamp':datetime.now().astimezone().isoformat(),'event':event,**fields},ensure_ascii=False,default=str))
GROQ_MODEL_FALLBACKS=('openai/gpt-oss-20b','llama-3.3-70b-versatile')
GROQ_FALLBACK_CODES={'model_permission_blocked_org','model_permission_blocked_project','model_not_found','model_decommissioned','model_terms_required'}

def groq_error_info(raw,headers=None,status=None):
    try: data=json.loads(raw.decode('utf-8','replace') if isinstance(raw,bytes) else raw)
    except (ValueError,TypeError,AttributeError): data={}
    error=data.get('error',data) if isinstance(data,dict) else {}
    if isinstance(error,dict):
        message=error.get('message') or data.get('message')
        if message: return {'message':str(message),'code':error.get('code'),'type':error.get('type')}
    cf_ray=(headers.get('cf-ray') if headers else None)
    server=(headers.get('server','') if headers else '')
    body=(raw.decode('utf-8','replace') if isinstance(raw,bytes) else str(raw or '')).lower()
    if status==403 and ('cloudflare' in str(server).lower() or cf_ray or ('cloudflare' in body and '<html' in body)):
        return {'message':'Cloudflare edge가 Groq API 요청을 차단했습니다. 응답에 Cloudflare 차단 페이지가 포함되어 있습니다.','code':'cloudflare_403','type':'edge_access_denied','cf_ray':cf_ray}
    if status==403:
        return {'message':'Groq가 JSON API 오류 대신 HTTP 403 응답을 반환했습니다.','code':'non_json_403','type':'access_denied'}
    return {'message':str(error or '요청이 거부되었습니다.'),'code':None,'type':None}

def groq_chat_completion(api_key,messages,preferred_model=None,tool_choice='auto',tools=None):
    preferred_model=preferred_model or os.environ.get('GROQ_MODEL','openai/gpt-oss-120b')
    models=list(dict.fromkeys((preferred_model,*GROQ_MODEL_FALLBACKS)))
    last_error=None
    for index,model in enumerate(models):
        payload={'model':model,'messages':messages,'tools':AGENT_TOOLS if tools is None else tools,'tool_choice':tool_choice,'parallel_tool_calls':False,'max_completion_tokens':1200}
        req=urllib.request.Request('https://api.groq.com/openai/v1/chat/completions',data=json.dumps(payload).encode(),headers={'Authorization':'Bearer '+api_key,'Content-Type':'application/json','User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
        try:
            with urllib.request.urlopen(req,timeout=45) as response:
                return json.loads(response.read())['choices'][0]['message'],model,None
        except urllib.error.HTTPError as exc:
            detail=groq_error_info(exc.read(),exc.headers,exc.code);last_error={'status':exc.code,**detail}
            if exc.code in (403,404) and detail.get('code') in GROQ_FALLBACK_CODES and index<len(models)-1:
                continue
            return None,model,last_error
        except urllib.error.URLError as exc:
            reason=exc.reason
            return None,model,{'status':None,'code':'network_error','type':'connection_error','message':str(reason)[:180]}
        except (ValueError,KeyError,TypeError) as exc:
            return None,model,{'status':None,'code':'invalid_response','type':'response_error','message':str(exc)[:180]}
    return None,models[-1],last_error or {'status':None,'code':'no_available_model','message':'Groq에서 사용할 수 있는 모델을 찾지 못했습니다.'}

def cohort_benchmark(user,category):
    """Return a category average only from a fresh, exact, sourced cohort cache."""
    if category not in CATEGORIES:return None
    try:
        rows=db('cohort_benchmarks',query={'country':'eq.'+str(user.get('country') or 'KR'),'age_group':'eq.'+str(user.get('age_group') or '30-44'),'gender':'eq.'+str(user.get('gender') or ''),'occupation':'eq.'+str(user.get('occupation') or ''),'currency':'eq.'+str(user.get('currency') or 'KRW'),'select':'*','limit':'1'})
    except Exception:return None
    if not rows:return None
    row=rows[0]
    try:
        if datetime.fromisoformat(str(row.get('fetched_at','')).replace('Z','+00:00')) <= datetime.now(ZoneInfo('Asia/Seoul'))-timedelta(days=180):return None
    except (ValueError,TypeError):return None
    average=(row.get('averages') or {}).get(category)
    if not isinstance(average,(int,float)) or average<0 or not row.get('source_url'):return None
    return {'average':float(average),'source':row.get('source','출처 미상'),'year':row.get('year'),'status':row.get('status','unknown'),'country':row.get('country'),'age_group':row.get('age_group'),'gender':row.get('gender'),'occupation':row.get('occupation'),'currency':row.get('currency')}

def is_admin(user):
    return str(user.get('role','user')).strip().lower()=='admin'

def current_month_spend(expenses,category):
    month_key=__import__('datetime').datetime.now().strftime('%Y-%m')
    return sum(float(x['amount']) for x in expenses if x.get('category')==category and str(x.get('created_at','')).startswith(month_key))

def researched_cohort_benchmark(user, api_key):
    """Ask Groq to research an exact cohort using official statistical sources."""
    if not api_key:
        return None
    cohort = {key: str(user.get(key) or '').strip() for key in ('country','age_group','gender','occupation','currency')}
    cohort_label=' · '.join(cohort[k] for k in ('country','age_group','gender','occupation'))
    prompt = (
        '사용자 요청: "한국의 사무직, 여성, 30대 중반 나이의 하루 평균 지출을 알려줘.(고정비 제외)". '
        '사용자 프로필을 기준으로 답하고, 고정비와 주거비는 제외한 변동 지출만 조사하세요. '
        'Research official published household consumption/spending statistics for this exact demographic cohort: '
        + json.dumps(cohort, ensure_ascii=False) + '. Prefer KOSIS/Statistics Korea or another national statistics office. '
        'Only report amounts that the source actually supports. Do not infer a missing gender, age, occupation, or country dimension, '
        'do not use search snippets without an official source page, and do not invent values. Map official spending categories to '
        'food, transport, shopping, leisure only when the mapping is defensible; housing is a fixed cost and must be zero/excluded. '
        'Prefer published income-band rows for the exact cohort and return each band as {"label":"income range","monthly_averages":{"food":number,"transport":number,"housing":number,"shopping":number,"leisure":number}}. '
        'If published income-band rows are unavailable but the exact cohort overall average is published, return it as all_income_monthly_averages. '
        'Return only one JSON object: {"available":true,"income_groups":[income-band rows],"all_income_monthly_averages":null,'
        '"source":"institution and table/report title","source_url":"direct official URL","year":number,"cohort":'+json.dumps(cohort_label,ensure_ascii=False)+'}. '
        'If the official data does not support the exact cohort or required categories, return {"available":false}. '
        'Amounts must be in '+cohort['currency']+' per month. The source URL must be on an official government/statistics domain.'
    )
    payload={'model':'openai/gpt-oss-20b','messages':[{'role':'user','content':prompt}],
             'tools':[{'type':'browser_search'}],'tool_choice':'required','citation_options':'enabled',
             'temperature':0,'max_completion_tokens':1400}
    req=urllib.request.Request('https://api.groq.com/openai/v1/chat/completions',data=json.dumps(payload).encode(),headers={'Authorization':'Bearer '+api_key,'Content-Type':'application/json','User-Agent':'Mozilla/5.0'})
    with urllib.request.urlopen(req,timeout=60) as response:
        message=json.loads(response.read())['choices'][0]['message']
    content=message.get('content') or ''
    start=content.find('{'); end=content.rfind('}')
    if start<0 or end<start: return None
    try: data=json.loads(content[start:end+1])
    except ValueError: return None
    if data.get('available') is not True: return None
    if str(data.get('cohort') or '').strip().casefold()!=cohort_label.casefold(): return None
    source_url=str(data.get('source_url') or '').strip()
    parsed=urlparse(source_url)
    host=(parsed.hostname or '').lower()
    official=host.endswith('.go.kr') or host.endswith('.gov') or host.endswith('.gov.uk') or host.endswith('.gov.au') or host.endswith('.gc.ca') or host=='kosis.kr' or host.endswith('.kosis.kr')
    def valid_averages(values):
        return isinstance(values,dict) and all(isinstance(values.get(k),(int,float)) and not isinstance(values.get(k),bool) and 0<=values[k]<=1e12 for k in CATEGORIES)
    groups=data.get('income_groups')
    group_values=[]
    if isinstance(groups,list) and groups:
        for group in groups:
            if not isinstance(group,dict) or not str(group.get('label') or '').strip() or not valid_averages(group.get('monthly_averages')):
                return None
            variable_costs={**group['monthly_averages'],'housing':0}
            group_values.append({'label':str(group['label']).strip()[:100],'monthly_averages':variable_costs})
        averages={k:sum(item['monthly_averages'][k] for item in group_values)/len(group_values) for k in CATEGORIES}
        income_scope='소득 구간 단순평균 ('+', '.join(x['label'] for x in group_values)+')'
    else:
        averages=data.get('all_income_monthly_averages')
        if not valid_averages(averages): return None
        averages={**averages,'housing':0}
        group_values=[]
        income_scope='통계표의 전체 소득 평균'
    if parsed.scheme!='https' or not official:
        return None
    year=data.get('year')
    if isinstance(year,bool) or not isinstance(year,int) or year<1990 or year>date.today().year+1: return None
    return {'country':cohort['country'],'age_group':cohort['age_group'],'gender':cohort['gender'],'occupation':cohort['occupation'],'currency':cohort['currency'],
            'averages':averages,'income_group_averages':group_values,'income_scope':income_scope,'source':str(data.get('source') or '공식 통계자료')[:200],'source_url':source_url,'year':year,'status':'official','fetched_at':datetime.now(ZoneInfo('Asia/Seoul')).isoformat()}

def researched_overall_benchmark(user, api_key):
    """Research a country's overall official household expenditure after exact data is unavailable."""
    country=str(user.get('country') or 'KR').strip().upper()
    currency=str(user.get('currency') or 'KRW').strip().upper()
    prompt=(
        'Use browser search to find the latest official national statistics for overall household monthly consumption/expenditure '
        'for all households in country '+country+'. Do not filter by age, gender, occupation, or income. '
        'Map the published table to monthly averages for food, transport, housing, shopping, and leisure. '
        'Return only values supported by the cited official table, in '+currency+'. If the source cannot support all five categories, say unavailable. '
        'Return exactly one JSON object: {"available":true,"monthly_averages":{"food":0,"transport":0,"housing":0,"shopping":0,"leisure":0},'
        '"source":"official institution and table title","source_url":"direct official HTTPS table URL","year":2025}. '
        'If unavailable return {"available":false}. Source URL must be an official government/statistics domain.'
    )
    payload={'model':'openai/gpt-oss-20b','messages':[{'role':'user','content':prompt}],
             'tools':[{'type':'browser_search'}],'tool_choice':'required','citation_options':'enabled',
             'temperature':0,'max_completion_tokens':1000}
    req=urllib.request.Request('https://api.groq.com/openai/v1/chat/completions',data=json.dumps(payload).encode(),headers={'Authorization':'Bearer '+api_key,'Content-Type':'application/json','User-Agent':'Mozilla/5.0'})
    with urllib.request.urlopen(req,timeout=60) as response:
        message=json.loads(response.read())['choices'][0]['message']
    content=message.get('content') or ''; start=content.find('{'); end=content.rfind('}')
    if start<0 or end<start:return None
    try:data=json.loads(content[start:end+1])
    except ValueError:return None
    averages=data.get('monthly_averages')
    if data.get('available') is not True or not isinstance(averages,dict):return None
    if any(not isinstance(averages.get(k),(int,float)) or isinstance(averages.get(k),bool) or not 0<=averages[k]<=1e12 for k in CATEGORIES):return None
    source_url=str(data.get('source_url') or '').strip(); parsed=urlparse(source_url); host=(parsed.hostname or '').lower()
    official=host.endswith('.go.kr') or host.endswith('.gov') or host.endswith('.gov.uk') or host.endswith('.gov.au') or host.endswith('.gc.ca') or host=='kosis.kr'
    if parsed.scheme!='https' or not official:return None
    year=data.get('year')
    if isinstance(year,bool) or not isinstance(year,int) or year<1990 or year>date.today().year+1:return None
    return {'country':country,'age_group':'전체','gender':'전체','occupation':'전체','currency':currency,
            'averages':averages,'income_group_averages':[],'income_scope':'국가 전체 가구 통계 (연령·성별·직업 미구분)',
            'source':str(data.get('source') or '공식 통계자료')[:200],'source_url':source_url,'year':year,
            'status':'official','fetched_at':datetime.now(ZoneInfo('Asia/Seoul')).isoformat()}

def estimated_cohort_benchmark(user, api_key):
    """Ask Groq for a clearly labeled estimate when official research is unavailable."""
    if not api_key:return None
    country=str(user.get('country') or 'KR').strip().upper()
    currency=str(user.get('currency') or 'KRW').strip().upper()
    profile={key:str(user.get(key) or '').strip() for key in ('occupation','gender','age_group')}
    if not all(profile.values()):return None
    gender={'female':'여성','male':'남성'}.get(profile['gender'].lower(),profile['gender'])
    prompt=(
        f'Estimate average daily variable spending excluding fixed costs for a person in {country}, occupation '
        f'{profile["occupation"]}, gender {gender}, age group {profile["age_group"]}. '
        f'Return one JSON object only, in {currency}: {{"daily_total": positive integer, '
        '"daily_categories":{"food":number,"transport":number,"shopping":number,"leisure":number},'
        '"basis":"brief explanation"}}. Category amounts must sum to daily_total, exclude housing and all fixed costs. '
        'This is an estimate, not official statistical data. Do not claim a source. If you cannot estimate, return {"daily_total":0}.')
    message,model,error=groq_chat_completion(api_key,[{'role':'user','content':prompt}],tools=[])
    if error or not message:return None
    content=message.get('content') or ''; start=content.find('{'); end=content.rfind('}')
    if start<0 or end<start:return None
    try:data=json.loads(content[start:end+1])
    except ValueError:return None
    amount=data.get('daily_total'); categories=data.get('daily_categories')
    keys=('food','transport','shopping','leisure')
    if isinstance(amount,bool) or not isinstance(amount,(int,float)) or not 1<=amount<=10000000:return None
    if not isinstance(categories,dict) or any(isinstance(categories.get(k),bool) or not isinstance(categories.get(k),(int,float)) or categories[k]<0 for k in keys):return None
    if abs(sum(categories[k] for k in keys)-amount)>max(3,amount*.03):return None
    days_in_month=(date.today().replace(day=28)+timedelta(days=4)).replace(day=1)-timedelta(days=1)
    monthly={k:round(categories.get(k,0)*days_in_month.day) for k in CATEGORIES}
    monthly['housing']=0
    monthly['food']+=round(amount*days_in_month.day)-sum(monthly.values())
    return {'country':country,'age_group':profile['age_group'],'gender':profile['gender'],'occupation':profile['occupation'],'currency':currency,
            'averages':monthly,'income_group_averages':[],'income_scope':'Groq AI 추정 (고정비·주거비 제외)',
            'source':'Groq AI 추정','source_url':'','year':date.today().year,'status':'ai_estimate',
            'fetched_at':datetime.now(ZoneInfo('Asia/Seoul')).isoformat(),'model':model}

def daily_cohort_budget(user, day, api_key=None, allow_research=True):
    """Return a daily allowance from exact data or a clearly labeled national average."""
    matched = []
    # Reuse verified Groq research for this exact cohort; refresh it every 180 days.
    cached = []
    try:
        cached=db('cohort_benchmarks',query={'country':'eq.'+str(user.get('country') or 'KR'),'age_group':'eq.'+str(user.get('age_group') or '30-44'),'gender':'eq.'+str(user.get('gender') or ''),'occupation':'eq.'+str(user.get('occupation') or ''),'currency':'eq.'+str(user.get('currency') or 'KRW'),'select':'*','limit':'1'})
    except Exception: cached=[]
    if cached:
        row=cached[0]
        try:
            datetime.fromisoformat(str(row.get('fetched_at','')).replace('Z','+00:00'))
            fresh=True # Exact profile benchmark is pinned until the profile changes.
        except (ValueError,TypeError): fresh=False
        if fresh: matched=[row]
    if not matched:
        try:
            overall_rows=db('cohort_benchmarks',query={'country':'eq.'+str(user.get('country') or 'KR'),'age_group':'eq.전체','gender':'eq.전체','occupation':'eq.전체','currency':'eq.'+str(user.get('currency') or 'KRW'),'select':'*','limit':'1'})
            if overall_rows:
                row=overall_rows[0]
                fresh=datetime.fromisoformat(str(row.get('fetched_at','')).replace('Z','+00:00')) > datetime.now(ZoneInfo('Asia/Seoul'))-timedelta(days=180)
                if fresh:matched=[row]
        except Exception:pass
    if not matched and api_key and allow_research:
        generated=None
        try: generated=researched_cohort_benchmark(user,api_key)
        except Exception as exc: log_event('benchmark.exact_research_failed',country=user.get('country'),error=str(exc)[:180])
        if generated:log_event('benchmark.exact_found',country=user.get('country'),year=generated.get('year'))
        else:
            log_event('benchmark.exact_not_found',country=user.get('country'))
            try: generated=researched_overall_benchmark(user,api_key)
            except Exception as exc: log_event('benchmark.overall_research_failed',country=user.get('country'),error=str(exc)[:180])
            if generated:log_event('benchmark.overall_fallback_found',country=user.get('country'),year=generated.get('year'))
        if not generated:
            try: generated=estimated_cohort_benchmark(user,api_key)
            except Exception as exc: log_event('benchmark.ai_estimate_failed',country=user.get('country'),error=str(exc)[:180])
            if generated:log_event('benchmark.ai_estimate_created',country=user.get('country'),model=generated.get('model'))
        if generated:
            try:
                persisted={key:value for key,value in generated.items() if key!='model'}
                db('cohort_benchmarks','POST',{'on_conflict':'country,age_group,gender,occupation,currency'},persisted,prefer='resolution=merge-duplicates,return=minimal')
                matched=[generated]
            except Exception as exc: log_event('benchmark.persist_failed',country=user.get('country'),status=generated.get('status'),error=str(exc)[:180])
    if not matched and not api_key:
        return None
    if matched:
        matched = matched[0]
        averages = {**(matched.get('averages') or {}),'housing':0}
        cohort_keys=('country','age_group','gender','occupation','currency')
        exact=all(str(matched.get(k) or '').strip().casefold()==str(user.get(k) or '').strip().casefold() for k in cohort_keys)
        overall=matched.get('income_scope','').startswith('국가 전체 가구 통계') and str(matched.get('country')).upper()==str(user.get('country') or 'KR').upper() and str(matched.get('currency')).upper()==str(user.get('currency') or 'KRW').upper()
        valid_source=bool(matched.get('source_url')) if matched.get('status')!='ai_estimate' else True
        if (exact or overall) and averages and all(isinstance(averages.get(k),(int,float)) and averages[k]>=0 for k in CATEGORIES) and valid_source:
            days_in_month = (date(day.year+(day.month==12),1 if day.month==12 else day.month+1,1)-timedelta(days=1)).day
            scope=matched.get('income_scope','통계표의 전체 소득 평균')
            return {'amount': round(sum(averages[k] for k in CATEGORIES)/days_in_month), 'monthly_total': sum(averages[k] for k in CATEGORIES), 'daily_categories':{k:round(averages[k]/days_in_month,2) for k in CATEGORIES}, 'source': matched.get('source','출처 미상'), 'source_url':matched.get('source_url'),'year': matched.get('year'), 'income_scope':scope, 'scope_label':'AI 추정 값' if matched.get('status')=='ai_estimate' else ('전체 공식 통계 값' if overall else '프로필 일치 공식 통계 값'),'status': matched.get('status','unknown'), 'cohort': '국가 전체 가구' if overall else f"{matched.get('country')} · {matched.get('age_group')} · {matched.get('gender')} · {matched.get('occupation')}"}
    return None

def settle_due_days(user, api_key=None, allow_research=True):
    """At 05:00 KST or later, settle yesterday once using yesterday's allowance."""
    try:
        tz=ZoneInfo('Asia/Seoul'); now=datetime.now(tz); today=now.date(); yesterday=today-timedelta(days=1)
        if now.hour < 5:return
        try:
            created=datetime.fromisoformat(str(user.get('created_at','')).replace('Z','+00:00')).astimezone(tz).date()
        except (ValueError,TypeError): created=today
        if created>yesterday:return
        start=yesterday
        expenses=db('expenses',query={'user_id':'eq.'+str(user['id']),'created_at':f'gte.{start.isoformat()}T00:00:00+09:00','select':'amount,created_at','order':'created_at.asc','limit':'5000'})
        spent=0
        for expense in expenses:
            try: day=datetime.fromisoformat(str(expense['created_at']).replace('Z','+00:00')).astimezone(tz).date()
            except (ValueError,TypeError): continue
            if day==yesterday:spent+=float(expense['amount'])
        benchmark=daily_cohort_budget(user,yesterday,api_key,allow_research=allow_research)
        if not benchmark:return
        allowance=float(benchmark['amount'])
        # Points are the rounded, non-negative remainder from yesterday's
        # allowance. Keep the allowance and spend on the settlement row so
        # the UI can explain the exact calculation later.
        earned=max(0,int(round(allowance-spent)))
        candidate={'user_id':user['id'],'settlement_date':yesterday.isoformat(),'allowance':round(allowance,2),'spent':round(spent,2),'points_earned':earned,'benchmark_available':True}
        inserted=db('daily_settlements','POST',{'on_conflict':'user_id,settlement_date'},candidate,prefer='resolution=ignore-duplicates,return=representation')
        if inserted and earned:
            db('users','PATCH',{'id':'eq.'+str(user['id'])},{'points':int(user.get('points',0) or 0)+earned},prefer='return=minimal')
    except Exception as exc:
        log_event('settlement.failed',user_id=user.get('id'),error=str(exc)[:240])

def explicit_expense_request(text):
    """Recognize explicit Korean expense-entry requests so the model must call a tool."""
    import re
    text=str(text or '')
    has_amount=bool(re.search(r'\d[\d,]*(?:\.\d+)?\s*원?',text))
    has_intent=bool(re.search(r'(추가|기록|등록|입력|적어|써\s*줘|넣어\s*줘)',text))
    has_expense=bool(re.search(r'(지출|결제|소비|쓴\s*돈)',text))
    return has_amount and has_intent and has_expense

AGENT_TOOLS=[
 {'type':'function','function':{'name':'record_expense','description':'로그인한 사용자가 요청한 지출을 기록합니다. 설명이나 분류가 없으면 설명은 지출, 분류는 기타로 지정합니다. 사용자가 기록/추가를 명시적으로 요청했을 때만 호출합니다.','parameters':{'type':'object','properties':{'description':{'type':'string'},'amount':{'type':'number'},'category':{'type':'string','enum':EXPENSE_CATEGORIES}},'required':['description','amount','category'],'additionalProperties':False}}},
 {'type':'function','function':{'name':'customize_village','description':'집 또는 의상을 사용자가 요청한 항목으로 변경합니다. 항목이 지정되지 않았으면 호출하지 않습니다.','parameters':{'type':'object','properties':{'field':{'type':'string','enum':['house','outfit']},'item':{'type':'string','description':'현재 게임 설정의 집/의상 이름 중 하나'}},'required':['field','item'],'additionalProperties':False}}},
 {'type':'function','function':{'name':'set_quest','description':'오늘의 퀘스트 문구를 사용자가 요청한 내용으로 설정합니다.','parameters':{'type':'object','properties':{'title':{'type':'string'}},'required':['title'],'additionalProperties':False}}},
 {'type':'function','function':{'name':'complete_quest','description':'사용자가 퀘스트 완료 처리를 요청했을 때 퀘스트를 완료하고 보상을 반영합니다.','parameters':{'type':'object','properties':{},'additionalProperties':False}}},
 {'type':'function','function':{'name':'set_game_config','description':'게임 편집기의 보상 숫자나 분류/아이템 이름을 사용자가 요청한 값으로 변경합니다.','parameters':{'type':'object','properties':{'key':{'type':'string','enum':['quest_xp','entry_xp','under_budget_xp','level_xp','categories','outfits','houses']},'value':{}},'required':['key','value'],'additionalProperties':False}}}
]

def chat_tools_for_message(text):
    """Hide the expense writer unless the latest message explicitly asks to record a cost."""
    if explicit_expense_request(text):return AGENT_TOOLS
    return [tool for tool in AGENT_TOOLS if tool.get('function',{}).get('name')!='record_expense']

def global_config_owner_id():
    rows=db('users',query={'username':'eq.admin1','select':'id','limit':'1'})
    if not rows: raise ValueError('전역 설정 관리자 계정을 찾을 수 없습니다.')
    return str(rows[0]['id'])

def validate_game_config_updates(config, updates):
    allowed=('quest_xp','entry_xp','under_budget_xp','level_xp','categories','outfits','houses')
    if not isinstance(updates,dict) or not updates or any(key not in allowed for key in updates): raise ValueError('지원하지 않는 설정입니다.')
    result={**DEFAULT_CONFIG,**(config or {})}
    for key,value in updates.items():
        if key in ('quest_xp','entry_xp','under_budget_xp','level_xp'):
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or int(value)!=value or value < (1 if key=='level_xp' else 0) or value>100000: raise ValueError('경험치는 허용 범위의 정수여야 합니다.')
            result[key]=int(value)
        else:
            expected=len(DEFAULT_CONFIG[key])
            if not isinstance(value,list) or len(value)!=expected or any(not isinstance(x,str) or not x.strip() or len(x.strip())>24 for x in value): raise ValueError(f'{key} 항목은 {expected}개의 이름(각 1~24자)이 필요합니다.')
            result[key]=[x.strip() for x in value]
    return result

def append_house_purchase(choices, category, choice):
    updated=dict(choices or {})
    if category in ('room','pet'):
        plural='rooms' if category=='room' else 'pets'
        previous=updated.get(plural)
        if not isinstance(previous,list):
            legacy=updated.get(category)
            previous=[legacy] if isinstance(legacy,str) and legacy else []
        updated[plural]=[*previous,choice]
        updated[category]=choice
    else:
        updated[category]=choice
    return updated

def execute_agent_tool(name,args,user,settings):
    uid=str(user['id']); cfg=settings.get('config_json') or DEFAULT_CONFIG
    if isinstance(cfg,str): cfg=json.loads(cfg)
    if name=='record_expense':
        desc=str(args.get('description') or '지출').strip()[:80]
        try: amount=float(args.get('amount',0))
        except (ValueError,TypeError): amount=0
        cat=args.get('category') or 'other'
        if not desc or amount<=0 or amount>100000000000 or cat not in EXPENSE_CATEGORIES: raise ValueError('지출 항목, 금액, 분류가 올바르지 않습니다.')
        earned=int(cfg.get('entry_xp',10)); expenses=db('expenses',query={'user_id':'eq.'+uid,'select':'amount,category,created_at'})
        benchmark=cohort_benchmark(user,cat) if cat in CATEGORIES else None; spent_before=current_month_spend(expenses,cat)
        if benchmark and spent_before+amount<=benchmark['average']: earned=int(cfg.get('under_budget_xp',40))
        db('expenses','POST',payload={'user_id':user['id'],'description':desc,'amount':amount,'category':cat,'xp':earned})
        try: db('users','PATCH',{'id':'eq.'+uid},{'xp':int(user.get('xp',0))+earned},prefer='return=minimal')
        except Exception: pass
        comparison=None
        if benchmark:
            after=spent_before+amount
            comparison={'category':cat,'cohort':f"{benchmark['country']} · {benchmark['age_group']} · {benchmark['gender']} · {benchmark['occupation']}",'monthly_average':benchmark['average'],'month_spend_after':after,'difference':after-benchmark['average'],'currency':benchmark['currency'],'source':benchmark['source'],'year':benchmark['year'],'status':benchmark['status'],'demo_only':benchmark['status']=='demo only'}
        log_event('expense.recorded',user_id=uid,source='ai',amount=amount,category=cat,xp=earned)
        return {'message':f'{desc} 지출 {amount:g} 기록 완료. 정산은 다음 날 진행됩니다.','xp':earned,'comparison':comparison,'refresh':True}
    if name=='customize_village':
        field=args.get('field'); item=str(args.get('item','')).strip()
        if field not in ('house','outfit'): raise ValueError('집 또는 의상만 변경할 수 있습니다.')
        list_key='houses' if field=='house' else 'outfits'; choices=cfg.get(list_key,DEFAULT_CONFIG[list_key])
        if item not in choices: raise ValueError('요청한 항목이 현재 선택지에 없습니다.')
        db('game_settings','PATCH',{'user_id':'eq.'+uid},{field:choices.index(item)},prefer='return=minimal')
        return {'message':f'{"집" if field=="house" else "의상"}을 {item}(으)로 변경','refresh':True}
    if name=='set_quest':
        title=str(args.get('title','')).strip()
        if not title or len(title)>100: raise ValueError('퀘스트는 1~100자로 입력해 주세요.')
        db('game_settings','PATCH',{'user_id':'eq.'+uid},{'quest':title,'quest_done':False},prefer='return=minimal')
        return {'message':f'퀘스트를 "{title}"(으)로 설정','refresh':True}
    if name=='complete_quest':
        if not settings.get('quest_done'):
            if settings.get('quest')=='첫 지출 기록하기' and not db('expenses',query={'user_id':'eq.'+uid,'select':'id','limit':'1'}): raise ValueError('첫 지출을 기록한 뒤 퀘스트를 완료할 수 있습니다.')
            reward=int(cfg.get('quest_xp',60))
            db('users','PATCH',{'id':'eq.'+uid},{'xp':int(user['xp'])+reward},prefer='return=minimal')
            db('game_settings','PATCH',{'user_id':'eq.'+uid},{'quest_done':True},prefer='return=minimal')
        return {'message':'퀘스트 완료 처리','refresh':True}
    if name=='set_game_config':
        if not is_admin(user): raise ValueError('게임 편집기는 관리자만 사용할 수 있습니다.')
        key=args.get('key'); cfg=validate_game_config_updates(cfg,{key:args.get('value')})
        owner=global_config_owner_id()
        db('game_settings','PATCH',{'user_id':'eq.'+owner},{'config_json':cfg},prefer='return=minimal')
        return {'message':f'{key} 설정 저장 완료','refresh':True}
    raise ValueError('지원하지 않는 AI 작업입니다.')

def db(table, method='GET', query=None, payload=None, prefer='return=representation'):
    base=os.environ.get('SUPABASE_URL','').rstrip('/')
    key=os.environ.get('SUPABASE_SERVICE_ROLE_KEY','')
    if not base or not key: raise RuntimeError('Supabase 설정이 필요합니다. SUPABASE_URL과 SUPABASE_SERVICE_ROLE_KEY를 설정해 주세요.')
    url=f"{base}/rest/v1/{table}"+(('?'+urlencode(query,doseq=True)) if query else '')
    data=None if payload is None else json.dumps(payload,ensure_ascii=False).encode()
    headers={'apikey':key,'Content-Type':'application/json','Prefer':prefer}
    # New Supabase secret keys are opaque API keys, not JWTs. Sending one as
    # Authorization: Bearer causes Supabase to reject it as an invalid JWT.
    if not key.startswith('sb_secret_'): headers['Authorization']='Bearer '+key
    req=urllib.request.Request(url,data=data,method=method,headers=headers)
    with urllib.request.urlopen(req,timeout=20) as r:
        raw=r.read(); return json.loads(raw) if raw else []

def hashed_pin(pin,salt): return hashlib.pbkdf2_hmac('sha256',pin.encode(),bytes.fromhex(salt),240000).hex()
def client_ip(handler):
    forwarded=handler.headers.get('X-Forwarded-For','').split(',')[-1].strip()
    candidate=forwarded or handler.client_address[0]
    try:return str(ipaddress.ip_address(candidate))
    except ValueError:return str(handler.client_address[0])

def grant_user_points(actor, target_id, amount):
    if not is_admin(actor):
        raise PermissionError('관리자만 포인트를 지급할 수 있습니다.')
    if isinstance(target_id,bool) or not str(target_id).isdigit() or int(target_id)<1:
        raise ValueError('사용자 계정을 확인해 주세요.')
    if isinstance(amount,bool) or not isinstance(amount,int) or amount<1 or amount>1_000_000:
        raise ValueError('지급 포인트는 1~1,000,000 사이의 정수여야 합니다.')
    target_id=int(target_id)
    for _ in range(3):
        rows=db('users',query={'id':'eq.'+str(target_id),'select':'id,points','limit':'1'})
        if not rows:
            raise LookupError('사용자 계정을 찾을 수 없습니다.')
        current=int(rows[0].get('points') or 0)
        updated=current+amount
        if updated>2_147_483_647:
            raise ValueError('계정의 포인트 한도를 초과합니다.')
        result=db('users','PATCH',{'id':'eq.'+str(target_id),'points':'eq.'+str(current)},{'points':updated})
        if result:
            return {'user_id':target_id,'points':int(result[0].get('points',updated)),'granted':amount}
    raise RuntimeError('포인트가 동시에 변경되었습니다. 다시 시도해 주세요.')

def session_user(handler):
    cookie=handler.headers.get('Cookie','')
    token=next((x.strip().split('=',1)[1] for x in cookie.split(';') if x.strip().startswith('pocket_session=')),None)
    if not token: return None
    token_hash=hashlib.sha256(token.encode()).hexdigest()
    rows=db('sessions',query={'token_hash':'eq.'+token_hash,'select':'user_id','limit':'1'})
    if not rows:return None
    try:db('sessions','PATCH',{'token_hash':'eq.'+token_hash},{'last_seen_at':datetime.now(ZoneInfo('UTC')).isoformat(),'ip_address':client_ip(handler),'user_agent':handler.headers.get('User-Agent','')[:500]},prefer='return=minimal')
    except Exception:pass
    users=db('users',query={'id':'eq.'+str(rows[0]['user_id']),'select':'*','limit':'1'})
    return users[0] if users else None

class Handler(SimpleHTTPRequestHandler):
 def __init__(self,*a,**kw):super().__init__(*a,directory=str(ROOT/'web'),**kw)
 def log_message(self,*a):pass
 def end_headers(self):
  if not any(line.lower().startswith(b'cache-control:') for line in self._headers_buffer):self.send_header('Cache-Control','no-cache')
  super().end_headers()
 def respond(self,data,status=200,headers=None):
  log_event('http.response',method=getattr(self,'command',''),path=urlparse(getattr(self,'path','')).path,status=status)
  raw=json.dumps(data,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store')
  for k,v in (headers or {}).items():self.send_header(k,v)
  self.end_headers();self.wfile.write(raw)
 def body(self):
  n=int(self.headers.get('Content-Length',0) or 0)
  if n>64000:raise ValueError('요청이 너무 큽니다.')
  v=json.loads(self.rfile.read(n) or b'{}')
  if not isinstance(v,dict):raise ValueError('요청 형식이 올바르지 않습니다.')
  return v
 def auth_required(self):
  user=session_user(self)
  if not user:self.respond({'error':'로그인이 필요합니다.'},401);return None
  return user
 def do_GET(self):
  cancel_pending_shutdown()
  path=urlparse(self.path).path
  log_event('http.request',method='GET',path=path)
  if path=='/healthz':
   self.send_response(200);self.send_header('Content-Type','text/plain; charset=utf-8');self.send_header('Content-Length','2');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(b'ok');return
  if path=='/api/config-public':return self.respond({'configured':bool(os.environ.get('SUPABASE_URL') and os.environ.get('SUPABASE_SERVICE_ROLE_KEY'))})
  if path=='/api/session':return self.respond({'authenticated':bool(session_user(self))})
  if path=='/api/budget':
   try:
    u=self.auth_required()
    if not u:return
    rows=db('game_settings',query={'user_id':'eq.'+str(u['id']),'select':'api_key','limit':'1'})
    key=os.environ.get('GROQ_API_KEY') or (rows[0].get('api_key','') if rows else '')
    settle_due_days(u,key,allow_research=True)
    budget=daily_cohort_budget(u,datetime.now(ZoneInfo('Asia/Seoul')).date(),key,allow_research=True)
    return self.respond({'daily_budget':budget})
   except Exception as e:
    log_event('budget.load_failed',error=str(e)[:300])
    return self.respond({'error':'공식 통계를 불러오지 못했어요.'},503)
  if path=='/api/admin-data':
   try:
    u=self.auth_required()
    if not u:return
    if not is_admin(u):return self.respond({'error':'관리자만 사용할 수 있습니다.'},403)
    requests=db('admin_requests',query={'status':'eq.pending','select':'id,username,profile_json,requested_at','order':'requested_at.asc','limit':'100'})
    users=db('users',query={'select':'id,username,name,role,points,country,age_group,gender,occupation,currency,created_at','order':'created_at.desc','limit':'500'})
    sessions=db('sessions',query={'select':'user_id,created_at,last_seen_at,ip_address,user_agent','order':'last_seen_at.desc','limit':'500'})
    cutoff=datetime.now(ZoneInfo('UTC'))-timedelta(minutes=15)
    online=[]
    for row in sessions:
     try:
      seen=datetime.fromisoformat(str(row.get('last_seen_at') or row.get('created_at')).replace('Z','+00:00'))
      if seen<cutoff:continue
     except (ValueError,TypeError):continue
     owner=next((x for x in users if str(x['id'])==str(row['user_id'])),None)
     if owner:online.append({**row,'username':owner['username'],'name':owner.get('name','')})
    return self.respond({'requests':requests,'users':users,'sessions':online})
   except Exception as e:
    log_event('admin.data_failed',error=str(e)[:300]);return self.respond({'error':'관리자 정보를 불러오지 못했어요.'},503)
  if path=='/api/state':
   try:
    u=self.auth_required()
    if not u:return
    srows=db('game_settings',query={'user_id':'eq.'+str(u['id']),'select':'*','limit':'1'});s=srows[0] if srows else {'outfit':0,'house':0,'quest':'첫 지출 기록하기','quest_done':False,'config_json':DEFAULT_CONFIG,'api_key':''}
    benchmark_key=os.environ.get('GROQ_API_KEY') or s.get('api_key','')
    settle_due_days(u,benchmark_key,allow_research=False)
    try:
     users=db('users',query={'id':'eq.'+str(u['id']),'select':'*','limit':'1'})
     if users: u=users[0]
    except Exception: pass
    u['points']=int(u.get('points',0) or 0)
    u['farm_level']=int(u.get('farm_level',1) or 1)
    u['house_level']=int(u.get('house_level',1) or 1)
    global_rows=db('users',query={'username':'eq.admin1','select':'id','limit':'1'})
    global_settings=db('game_settings',query={'user_id':'eq.'+str(global_rows[0]['id']),'select':'config_json','limit':'1'}) if global_rows else []
    cfg=(global_settings[0].get('config_json') if global_settings else None) or s.get('config_json') or DEFAULT_CONFIG
    if isinstance(cfg,str):cfg=json.loads(cfg)
    cfg={**DEFAULT_CONFIG,**cfg}
    if len(cfg.get('categories',[]))==5:cfg['categories']=[*cfg['categories'],'기타']
    try:
     expenses=db('expenses',query={'user_id':'eq.'+str(u['id']),'select':'*','order':'created_at.desc','limit':'40'})
    except Exception:
     expenses=[]
    month_key=__import__('datetime').datetime.now().strftime('%Y-%m')
    month=[]
    for cat in EXPENSE_CATEGORIES:
     total=sum(float(x['amount']) for x in expenses if x.get('category')==cat and str(x.get('created_at','')).startswith(month_key))
     if total:month.append({'category':cat,'amount':total})
    s.pop('api_key',None);s.pop('has_api_key',None)
    now=datetime.now(ZoneInfo('Asia/Seoul')).date();budget=daily_cohort_budget(u,now,benchmark_key,allow_research=False)
    try:
     settlements=db('daily_settlements',query={'user_id':'eq.'+str(u['id']),'select':'settlement_date,allowance,spent,points_earned,benchmark_available','order':'settlement_date.desc','limit':'14'})
    except Exception:
     settlements=[]
    try:
     ranking=db('users',query={'select':'id,name,points','order':'points.desc,created_at.asc','limit':'100'})
    except Exception:
     ranking=[{'id':u['id'],'name':u.get('name','나'),'points':u['points']}]
    rank=next((i+1 for i,row in enumerate(ranking) if row['id']==u['id']),1)
    return self.respond({'user':u,'is_admin':is_admin(u),'settings':s,'expenses':expenses,'month':month,'config':cfg,'daily_budget':budget,'settlements':settlements,'ranking':ranking[:10],'rank':rank})
   except Exception as e:return self.respond({'error':str(e)},503)
  if path.startswith('/api/'):return self.respond({'error':'찾을 수 없는 API입니다.'},404)
  if path=='/':self.path='/index.html'
  return super().do_GET()
 def do_POST(self):
  try:
   path=urlparse(self.path).path; d=self.body()
   log_event('http.request',method='POST',path=path)
   if path=='/api/shutdown':
    origin=urlparse(self.headers.get('Origin',''))
    if not ipaddress.ip_address(self.client_address[0]).is_loopback or not origin.netloc or origin.netloc.casefold()!=self.headers.get('Host','').casefold():return self.respond({'error':'허용되지 않은 요청입니다.'},403)
    self.respond({'ok':True});stop_after_idle_close();return
   cancel_pending_shutdown()
   if path in ('/api/signup','/api/login'):
    username=str(d.get('username','')).strip().lower();pin=str(d.get('pin',''))
    if not (3<=len(username)<=32 and username.replace('_','').replace('-','').isalnum()):return self.respond({'error':'아이디는 영문·숫자·_·- 조합으로 3~32자 입력해 주세요.'},400)
    if len(pin)!=5 or not pin.isdigit():return self.respond({'error':'비밀번호 번호는 숫자 5자리로 입력해 주세요.'},400)
    rows=db('users',query={'username':'eq.'+username,'select':'*','limit':'1'})
    if path.endswith('signup'):
     if rows:return self.respond({'error':'이미 사용 중인 아이디입니다.'},409)
     if d.get('gender') not in ('female','male'):return self.respond({'error':'성별을 선택해 주세요.'},400)
     profile={'gender':d['gender'],'name':str(d.get('name','')).strip()[:40],'country':str(d.get('country','KR'))[:2],'age_group':str(d.get('age_group','30-44'))[:10],'occupation':str(d.get('occupation',''))[:40],'currency':str(d.get('currency','KRW'))[:3]}
     salt=secrets.token_hex(16);pin_hash=hashed_pin(pin,salt)
     if username.startswith('admin'):
      if d.get('request_admin') is not True:return self.respond({'error':'인가된 관리자만 admin으로 시작하는 아이디를 만들 수 있습니다. 관리자 계정을 신청해 주세요.'},403)
      existing_request=db('admin_requests',query={'username':'eq.'+username,'status':'eq.pending','select':'id','limit':'1'})
      if existing_request:return self.respond({'error':'이미 관리자 계정 신청이 접수되어 있습니다.'},409)
      db('admin_requests','POST',payload={'username':username,'pin_hash':pin_hash,'pin_salt':salt,'profile_json':profile,'status':'pending'})
      return self.respond({'ok':True,'request_pending':True})
     u=db('users','POST',payload={'username':username,'pin_salt':salt,'pin_hash':pin_hash,**profile,'xp':0,'points':0,'farm_level':1,'house_level':1})[0]
     db('game_settings','POST',payload={'user_id':u['id'],'config_json':DEFAULT_CONFIG})
    else:
     if not rows or not hmac.compare_digest(rows[0]['pin_hash'],hashed_pin(pin,rows[0]['pin_salt'])):return self.respond({'error':'아이디 또는 비밀번호 번호가 올바르지 않습니다.'},401)
     u=rows[0]
    token=secrets.token_urlsafe(32);db('sessions','POST',payload={'user_id':u['id'],'token_hash':hashlib.sha256(token.encode()).hexdigest(),'ip_address':client_ip(self),'user_agent':self.headers.get('User-Agent','')[:500],'last_seen_at':datetime.now(ZoneInfo('UTC')).isoformat()})
    return self.respond({'ok':True},200,{'Set-Cookie':f'pocket_session={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000'})
   if path=='/api/logout':
    u=session_user(self)
    if u:
     token=next((x.strip().split('=',1)[1] for x in self.headers.get('Cookie','').split(';') if x.strip().startswith('pocket_session=')), '')
     db('sessions','DELETE',query={'token_hash':'eq.'+hashlib.sha256(token.encode()).hexdigest()},prefer='return=minimal')
    return self.respond({'ok':True},headers={'Set-Cookie':'pocket_session=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0'})
   if path=='/api/admin-requests/approve':
    u=self.auth_required()
    if not u:return
    if not is_admin(u):return self.respond({'error':'관리자만 사용할 수 있습니다.'},403)
    request_id=str(int(d.get('request_id',0)))
    pending=db('admin_requests',query={'id':'eq.'+request_id,'status':'eq.pending','select':'*','limit':'1'})
    if not pending:return self.respond({'error':'대기 중인 신청을 찾을 수 없습니다.'},404)
    request=pending[0];profile=request.get('profile_json') or {}
    exists=db('users',query={'username':'eq.'+request['username'],'select':'id','limit':'1'})
    if exists:return self.respond({'error':'이미 사용 중인 아이디입니다.'},409)
    created=db('users','POST',payload={'username':request['username'],'pin_hash':request['pin_hash'],'pin_salt':request['pin_salt'],'role':'admin',**profile,'xp':0,'points':0,'farm_level':1,'house_level':1})[0]
    db('game_settings','POST',payload={'user_id':created['id'],'config_json':DEFAULT_CONFIG})
    db('admin_requests','PATCH',{'id':'eq.'+request_id},{'status':'approved','reviewed_at':datetime.now(ZoneInfo('UTC')).isoformat(),'reviewed_by':u['id']},prefer='return=minimal')
    return self.respond({'ok':True})
   if path=='/api/admin-points':
    u=self.auth_required()
    if not u:return
    try:
     result=grant_user_points(u,d.get('user_id'),d.get('amount'))
     log_event('admin.points_granted',admin_id=u.get('id'),user_id=result['user_id'],amount=result['granted'],balance=result['points'])
     return self.respond({'ok':True,**result})
    except PermissionError as e:return self.respond({'error':str(e)},403)
    except ValueError as e:return self.respond({'error':str(e)},400)
    except LookupError as e:return self.respond({'error':str(e)},404)
    except Exception as e:
     log_event('admin.points_grant_failed',admin_id=u.get('id'),user_id=d.get('user_id'),error=str(e)[:200])
     return self.respond({'error':'포인트 지급에 실패했어요. 잠시 후 다시 시도해 주세요.'},503)
   u=self.auth_required()
   if not u:return
   uid=str(u['id']);settings=db('game_settings',query={'user_id':'eq.'+uid,'select':'*','limit':'1'})[0]
   if path=='/api/profile':
    patch={k:d[k] for k in ('name','gender','country','age_group','occupation','currency') if k in d}
    if 'gender' in patch and patch['gender'] not in ('female','male'):return self.respond({'error':'성별 선택이 올바르지 않습니다.'},400)
    db('users','PATCH',{'id':'eq.'+uid},patch,prefer='return=minimal');return self.respond({'ok':True})
   if path=='/api/expense':
    desc=str(d.get('description','')).strip();amount=float(d.get('amount',0));cat=d.get('category')
    if not desc or amount<=0 or cat not in EXPENSE_CATEGORIES:return self.respond({'error':'항목, 금액, 분류를 확인해 주세요.'},400)
    db('expenses','POST',payload={'user_id':u['id'],'description':desc,'amount':amount,'category':cat,'xp':0});return self.respond({'ok':True,'xp':0})
   if path=='/api/upgrade':
    kind=d.get('kind')
    if kind not in ('farm','house'):return self.respond({'error':'농장 또는 집을 선택해 주세요.'},400)
    level=int(u.get(kind+'_level',1));cost=level*100
    if int(u.get('points',0))<cost:return self.respond({'error':f'포인트가 부족해요. 다음 단계에는 {cost}포인트가 필요해요.'},400)
    db('users','PATCH',{'id':'eq.'+uid},{'points':int(u['points'])-cost,kind+'_level':level+1},prefer='return=minimal');return self.respond({'ok':True,'cost':cost})
   if path=='/api/world-choice':
    kind=str(d.get('kind','')); category=str(d.get('category','')); choice=str(d.get('choice',''))
    catalog={
     'farm':{'region':{'🌿':'에메랄드 숲','🏝️':'별빛 해변','🏜️':'모래 사막','🌸':'벚꽃 언덕','🏔️':'구름 산골'},'crop':{'🥕':'당근밭','🍓':'딸기밭','🌽':'옥수수밭','🌷':'꽃밭'},'animal':{'🦙':'알파카','🐑':'양','🐐':'염소','🐄':'소','🐖':'돼지','🦆':'오리','🐔':'닭'}},
     'house':{'interior':{'🪵':'포근한 원목','🌸':'벚꽃 파스텔','🌊':'바다빛 방','🌙':'별밤 아늑방'},'room':{'🛏️':'침실 추가','🎨':'작업실 추가','📚':'책방 추가'},'pet':{'🐶':'강아지','🐱':'고양이'}}}
    if kind not in catalog or category not in catalog[kind] or choice not in catalog[kind][category].values():return self.respond({'error':'선택 항목을 확인해 주세요.'},400)
    level=int(u.get(kind+'_level',1));cost=level*100
    if int(u.get('points',0))<cost:return self.respond({'error':f'포인트가 부족해요. 다음 확장에는 {cost}포인트가 필요해요.'},400)
    settings_key=kind+'_choices';choices=dict(settings.get(settings_key) or {})
    choices=append_house_purchase(choices,category,choice) if kind=='house' else {**choices,category:choice}
    db('game_settings','PATCH',{'user_id':'eq.'+uid},{settings_key:choices},prefer='return=minimal')
    db('users','PATCH',{'id':'eq.'+uid},{'points':int(u.get('points',0))-cost,kind+'_level':level+1},prefer='return=minimal')
    return self.respond({'ok':True,'cost':cost,'choice':choice})
   if path=='/api/quest':
    if not settings.get('quest_done') and settings.get('quest')=='첫 지출 기록하기' and not db('expenses',query={'user_id':'eq.'+uid,'select':'id','limit':'1'}):return self.respond({'error':'첫 지출을 기록한 뒤 퀘스트를 완료할 수 있습니다.'},400)
    if not settings.get('quest_done'):db('users','PATCH',{'id':'eq.'+uid},{'xp':int(u['xp'])+int(settings['config_json'].get('quest_xp',60))},prefer='return=minimal');db('game_settings','PATCH',{'user_id':'eq.'+uid},{'quest_done':True},prefer='return=minimal')
    return self.respond({'ok':True})
   if path=='/api/customize':
    f=d.get('field')
    if f not in ('house','outfit'):return self.respond({'error':'잘못된 설정입니다.'},400)
    total=len(DEFAULT_CONFIG['houses' if f=='house' else 'outfits']);db('game_settings','PATCH',{'user_id':'eq.'+uid},{f:(int(settings.get(f,0))+int(d.get('delta',1)))%total},prefer='return=minimal');return self.respond({'ok':True})
   if path=='/api/config':
    if not is_admin(u):return self.respond({'error':'게임 편집기는 관리자만 사용할 수 있습니다.'},403)
    try:cfg=validate_game_config_updates(settings.get('config_json') or DEFAULT_CONFIG,d)
    except ValueError as e:return self.respond({'error':str(e)},400)
    owner=global_config_owner_id();db('game_settings','PATCH',{'user_id':'eq.'+owner},{'config_json':cfg},prefer='return=minimal');return self.respond({'ok':True})
   if path=='/api/key':db('game_settings','PATCH',{'user_id':'eq.'+uid},{'api_key':str(d.get('api_key','')).strip()},prefer='return=minimal');return self.respond({'ok':True})
   if path=='/api/chat':
    key=os.environ.get('GROQ_API_KEY') or settings.get('api_key','')
    if not key:
     log_event('ai.chat_unavailable',user_id=uid,reason='server_key_not_configured')
     return self.respond({'error':'AI 도우미를 지금 사용할 수 없어요. 잠시 후 다시 시도해 주세요.'},503)
    hist=d.get('messages',[])
    if not isinstance(hist,list) or not hist or len(hist)>12:return self.respond({'error':'대화 기록이 올바르지 않습니다.'},400)
    for m in hist:
     if not isinstance(m,dict) or m.get('role') not in ('user','assistant') or not isinstance(m.get('content'),str) or not m['content'].strip() or len(m['content'])>2000:return self.respond({'error':'대화 메시지 형식이 올바르지 않습니다.'},400)
    recent=db('expenses',query={'user_id':'eq.'+uid,'select':'description,amount,category','order':'created_at.desc','limit':'8'});cfg=settings.get('config_json') or DEFAULT_CONFIG
    if isinstance(cfg,str):cfg=json.loads(cfg)
    context={'레벨':int(u['xp'])//max(1,int(cfg.get('level_xp',500)))+1,'경험치':u['xp'],'최근 지출':recent,'가능한 분류':cfg.get('categories',DEFAULT_CONFIG['categories']),'집 선택지':cfg.get('houses',DEFAULT_CONFIG['houses']),'의상 선택지':cfg.get('outfits',DEFAULT_CONFIG['outfits']),'동일 사용자군 월평균':{cat:cohort_benchmark(u,cat) for cat in CATEGORIES if cohort_benchmark(u,cat)}}
    system=('너는 한국어 생활비 게임의 친절한 AI 마을 운영자야. 간결하게 답해. 현재 정보: '+json.dumps(context,ensure_ascii=False)+
     '\n사용자가 지출 기록, 마을 꾸미기, 퀘스트 완료/설정, 게임 보상 또는 이름 변경을 명시적으로 요청하면 제공된 도구를 호출해 실제 반영해. 지출은 기록만 하고 포인트는 다음 날 정산하므로 즉시 포인트를 얻었다고 말하지 마. 금액만 있고 지출 기록 의도가 명확하면 설명은 "지출", 분류는 "other"로 기록해. 설명 또는 분류가 빠져도 그 기본값을 쓸 수 있어. 조언이나 요약만 요청하면 도구를 호출하지 마. 도구 실행 결과를 확인한 뒤 무엇이 반영됐는지 알려줘. 도구 인수는 사용자가 준 내용에 한정하고 임의로 추측하지 마.')
    msgs=[{'role':'system','content':system}]+hist; actions=[]; answer='';active_model=os.environ.get('GROQ_MODEL') or 'openai/gpt-oss-120b'
    latest_user_message=hist[-1].get('content') if hist[-1].get('role')=='user' else ''
    require_expense_tool=explicit_expense_request(latest_user_message)
    available_tools=chat_tools_for_message(latest_user_message)
    log_event('ai.chat_started',user_id=uid,message_count=len(hist),explicit_expense_request=require_expense_tool)
    for _ in range(4):
     choice,active_model,groq_error=groq_chat_completion(key,msgs,active_model,'required' if require_expense_tool and not actions else 'auto',available_tools)
     if groq_error:
      log_event('groq.request_failed',user_id=uid,model=active_model,status=groq_error.get('status'),code=groq_error.get('code'))
      if actions and all('error' not in action for action in actions):
       answer=next((action.get('message') for action in actions if isinstance(action.get('message'),str) and action['message'].strip()),'요청한 작업을 반영했어요.')
       log_event('agent.response_fallback',user_id=uid,reason='post_action_model_response_failed',action_count=len(actions))
       break
      status=groq_error.get('status');code=groq_error.get('code');reason=groq_error.get('message','요청이 실패했습니다.')
      label=f' ({status}' + (f'/{code}' if code else '') + ')' if status else ''
      hint=' Groq Console에서 해당 모델의 프로젝트/조직 권한을 확인해 주세요.' if code in ('model_permission_blocked_org','model_permission_blocked_project') else ''
      if groq_error.get('cf_ray'): hint+=f" Cloudflare Ray ID: {groq_error['cf_ray']}"
      return self.respond({'error':'AI 도우미 요청을 처리하지 못했어요. 잠시 후 다시 시도해 주세요.'},503)
     calls=choice.get('tool_calls') or []
     log_event('groq.response',user_id=uid,model=active_model,tool_calls=len(calls),tool_names=[c.get('function',{}).get('name') for c in calls],finish_reason=choice.get('finish_reason'))
     if not calls:
      if require_expense_tool and not actions:
       log_event('agent.required_tool_missing',user_id=uid,model=active_model,finish_reason=choice.get('finish_reason'))
       return self.respond({'error':'지출 기록 도구 호출을 받지 못해 기록하지 못했어요. 잠시 후 다시 시도해 주세요.'},502)
      answer=choice.get('content') or ('요청한 작업을 반영했어요.' if actions and all('error' not in x for x in actions) else '요청을 처리했어요.')
      break
     msgs.append({'role':'assistant','content':choice.get('content'),'tool_calls':calls})
     for call in calls[:4-len(actions)]:
      try:
       args=json.loads(call['function']['arguments'])
       log_event('agent.tool_started',user_id=uid,tool=call['function']['name'])
       result=execute_agent_tool(call['function']['name'],args,u,settings)
       log_event('agent.tool_succeeded',user_id=uid,tool=call['function']['name'])
       actions.append(result)
      except Exception as exc:
       log_event('agent.tool_failed',user_id=uid,tool=call.get('function',{}).get('name'),error=str(exc)[:300])
       result={'error':str(exc)[:240]}
      msgs.append({'role':'tool','tool_call_id':call['id'],'content':json.dumps(result,ensure_ascii=False)})
     if len(actions)>=4: break
    if not answer:
     answer='요청한 작업을 반영했어요.' if actions and all('error' not in x for x in actions) else '일부 작업을 처리하지 못했어요.'
    try:
     db('chat_messages','POST',payload={'user_id':u['id'],'role':'user','content':hist[-1]['content']},prefer='return=minimal')
     db('chat_messages','POST',payload={'user_id':u['id'],'role':'assistant','content':answer},prefer='return=minimal')
    except Exception as exc:
     log_event('chat.history_write_failed',user_id=uid,error_type=type(exc).__name__)
    return self.respond({'answer':answer,'actions':actions})
   return self.respond({'error':'찾을 수 없는 API입니다.'},404)
  except urllib.error.HTTPError as e:
   log_event('http.upstream_error',path=urlparse(self.path).path,status=e.code)
   # Keep the upstream status and safe PostgREST message so setup problems
   # (missing tables, invalid keys, schema cache) can be diagnosed in the UI.
   try:
    detail=json.loads(e.read().decode('utf-8','replace'))
    message=detail.get('message') or detail.get('hint') or detail.get('details') or 'Supabase 요청이 거부되었습니다.'
   except Exception: message='Supabase 요청이 거부되었습니다.'
   return self.respond({'error':f'Supabase 오류 ({e.code}): {str(message)[:300]}'},503)
  except urllib.error.URLError as e:
   log_event('http.network_error',path=urlparse(self.path).path,error=str(e.reason)[:200])
   reason=e.reason
   if isinstance(reason,socket.gaierror): message='Supabase 주소의 DNS 조회에 실패했습니다. 실행 환경의 인터넷/DNS 연결을 확인해 주세요.'
   elif isinstance(reason,TimeoutError): message='Supabase 연결 시간이 초과됐습니다. 네트워크 상태를 확인해 주세요.'
   else: message=f'Supabase에 연결할 수 없습니다: {str(reason)[:200]}'
   return self.respond({'error':message},503)
  except (ValueError,KeyError,TypeError) as e:
   log_event('http.validation_error',path=urlparse(self.path).path,error=str(e)[:300])
   return self.respond({'error':str(e)},400)
  except Exception as e:
   log_event('http.unhandled_error',path=urlparse(self.path).path,error=str(e)[:300])
   return self.respond({'error':str(e)},503)

HTTPD=None
SHUTDOWN_TIMER=None
SHUTDOWN_LOCK=threading.Lock()
def cancel_pending_shutdown():
 global SHUTDOWN_TIMER
 with SHUTDOWN_LOCK:
  if SHUTDOWN_TIMER:
   SHUTDOWN_TIMER.cancel();SHUTDOWN_TIMER=None
def stop_after_idle_close():
 global SHUTDOWN_TIMER
 with SHUTDOWN_LOCK:
  if SHUTDOWN_TIMER:SHUTDOWN_TIMER.cancel()
  SHUTDOWN_TIMER=threading.Timer(5,HTTPD.shutdown);SHUTDOWN_TIMER.daemon=True;SHUTDOWN_TIMER.start()
if __name__=='__main__':
 host=os.environ.get('HOST','0.0.0.0');port=int(os.environ.get('PORT','8000'))
 if not os.environ.get('SUPABASE_URL') or not os.environ.get('SUPABASE_SERVICE_ROLE_KEY'):print('Supabase 설정이 없습니다. .env.example과 supabase_schema.sql을 확인하세요.')
 try:
  httpd=ThreadingHTTPServer((host,port),Handler);HTTPD=httpd
 except PermissionError:
  print('서버 시작 실패: 현재 실행 환경에서 네트워크 소켓 생성이 차단되어 있습니다. 로컬 터미널에서 실행하거나 네트워크 바인딩이 허용된 환경을 사용해 주세요.',file=sys.stderr)
  raise SystemExit(1)
 except OSError as e:
  if e.errno==errno.EADDRINUSE: message=f'{host}:{port} 포트가 이미 사용 중입니다. 기존 모두의 가계부 서버를 종료한 뒤 다시 시작해 주세요. 실행 중인 Python 서버는 파일 변경을 자동으로 다시 읽지 않습니다. 다른 프로그램이 포트를 사용 중이면 PORT 환경 변수로 다른 포트를 지정해 주세요.'
  else: message=f'{host}:{port} 주소에 서버를 열 수 없습니다: {e}'
  print('서버 시작 실패: '+message,file=sys.stderr)
  raise SystemExit(1)
 print(f'포켓 자산을 열었습니다: http://{host}:{port}')
 try:httpd.serve_forever()
 except KeyboardInterrupt:print('\n서버를 종료합니다.')
 finally:httpd.server_close()
