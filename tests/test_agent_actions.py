import unittest
import io
import json
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
import urllib.error

import server


class AdminPointsTests(unittest.TestCase):
    def test_admin_can_grant_points_with_compare_and_swap(self):
        user={'id':4,'points':250}
        calls=[]
        def fake_db(table,method='GET',query=None,payload=None,prefer='return=representation'):
            calls.append((method,query,payload))
            if method=='GET':return [{'id':4,'points':user['points']}] if query.get('id')=='eq.4' else []
            if query.get('points')!=f"eq.{user['points']}":return []
            user['points']=payload['points']
            return [{'id':4,'points':user['points']}]
        with patch.object(server,'db',side_effect=fake_db):
            result=server.grant_user_points({'role':'admin'},4,100000)
        self.assertEqual(result,{'user_id':4,'points':100250,'granted':100000})
        self.assertEqual(calls[1][1],{'id':'eq.4','points':'eq.250'})

    def test_non_admin_cannot_grant_points(self):
        with self.assertRaises(PermissionError):server.grant_user_points({'role':'user'},4,100)

    def test_grant_rejects_non_integer_and_out_of_range_amounts(self):
        for amount in (0,-1,1.5,True,1_000_001):
            with self.subTest(amount=amount),self.assertRaises(ValueError):
                server.grant_user_points({'role':'admin'},4,amount)

    def test_grant_rejects_a_missing_target(self):
        with patch.object(server,'db',return_value=[]),self.assertRaises(LookupError):
            server.grant_user_points({'role':'admin'},999,100)


class RecordExpenseComparisonTests(unittest.TestCase):
    def setUp(self):
        self.user = {
            'id': 17, 'xp': 0, 'country': 'KR', 'age_group': '30-44',
            'gender':'female','occupation': 'employee', 'currency': 'KRW',
        }
        self.settings = {'config_json': server.DEFAULT_CONFIG.copy()}
        self.writes = []
        self.existing_expenses = []

        def fake_db(table, method='GET', query=None, payload=None, prefer='return=representation'):
            if method != 'GET':
                self.writes.append((table, method, query, payload))
                return []
            if table == 'expenses':
                return self.existing_expenses
            if table == 'cohort_benchmarks' and query.get('occupation') == 'eq.employee':
                return [{'country':'KR','age_group':'30-44','gender':'female','occupation':'employee','currency':'KRW',
                    'averages':{'food':550000},'source':'KOSIS','source_url':'https://kosis.kr/statHtml/statHtml.do','year':2025,
                    'status':'official','fetched_at':datetime.now(timezone.utc).isoformat()}]
            return []

        self.db_patch = patch.object(server, 'db', side_effect=fake_db)
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)

    def test_records_expense_and_returns_exact_cohort_comparison(self):
        result = server.execute_agent_tool('record_expense', {
            'description': '점심', 'amount': 12000, 'category': 'food',
        }, self.user, self.settings)

        comparison = result['comparison']
        self.assertEqual(comparison['cohort'], 'KR · 30-44 · female · employee')
        self.assertEqual(comparison['monthly_average'], 550000)
        self.assertEqual(comparison['month_spend_after'], 12000)
        self.assertEqual(comparison['difference'], -538000)
        self.assertFalse(comparison['demo_only'])
        self.assertTrue(any(t == 'expenses' and m == 'POST' for t, m, _, _ in self.writes))

    def test_generic_expense_uses_other_category_and_default_description(self):
        result = server.execute_agent_tool('record_expense', {'amount': 10000}, self.user, self.settings)
        inserted = next(payload for table, method, _, payload in self.writes if table == 'expenses' and method == 'POST')
        self.assertEqual(inserted['description'], '지출')
        self.assertEqual(inserted['amount'], 10000)
        self.assertEqual(inserted['category'], 'other')
        self.assertIsNone(result['comparison'])

    def test_does_not_substitute_a_different_occupation_cohort(self):
        self.user['occupation'] = 'teacher'
        result = server.execute_agent_tool('record_expense', {
            'description': '점심', 'amount': 12000, 'category': 'food',
        }, self.user, self.settings)

        self.assertIsNone(result['comparison'])
        self.assertEqual(result['xp'], server.DEFAULT_CONFIG['entry_xp'])

    def test_comparison_uses_the_month_total_before_the_new_entry(self):
        now = datetime.now(timezone.utc)
        self.existing_expenses = [
            {'category': 'food', 'amount': 100000, 'created_at': now.isoformat()},
            {'category': 'food', 'amount': 900000, 'created_at': (now - timedelta(days=40)).isoformat()},
            {'category': 'transport', 'amount': 50000, 'created_at': now.isoformat()},
        ]

        result = server.execute_agent_tool('record_expense', {
            'description': '점심', 'amount': 12000, 'category': 'food',
        }, self.user, self.settings)

        self.assertEqual(result['comparison']['month_spend_after'], 112000)
        self.assertEqual(result['comparison']['difference'], -438000)

    def test_regular_users_cannot_change_game_configuration_via_ai(self):
        with self.assertRaisesRegex(ValueError,'관리자만'):
            server.execute_agent_tool('set_game_config', {'key':'entry_xp','value':999}, self.user, self.settings)

    def test_admin_can_change_game_configuration_via_ai(self):
        self.user['role']='admin'
        with patch.object(server,'global_config_owner_id',return_value='1'):
            result=server.execute_agent_tool('set_game_config', {'key':'entry_xp','value':25}, self.user, self.settings)
        self.assertIn('설정 저장 완료',result['message'])
        self.assertTrue(any(table=='game_settings' and method=='PATCH' for table,method,_,_ in self.writes))


class GroqFallbackTests(unittest.TestCase):
    def test_explicit_korean_expense_entry_requires_recording_intent(self):
        self.assertTrue(server.explicit_expense_request('지출 10000원 추가해줘.'))
        self.assertTrue(server.explicit_expense_request('커피 결제 4,500원 기록'))
        self.assertFalse(server.explicit_expense_request('이번 달 지출이 얼마야?'))
        self.assertFalse(server.explicit_expense_request('오늘 10000원으로 뭘 살까?'))

    def test_expense_writer_is_hidden_from_non_expense_followups(self):
        followup_names = [tool['function']['name'] for tool in server.chat_tools_for_message('추가 됐니?')]
        expense_names = [tool['function']['name'] for tool in server.chat_tools_for_message('지출 1000원 추가해줘')]
        self.assertNotIn('record_expense', followup_names)
        self.assertIn('record_expense', expense_names)

    def test_tool_choice_is_forwarded_to_groq(self):
        captured = {}
        response = io.BytesIO(json.dumps({'choices': [{'message': {'tool_calls': []}}]}).encode())
        def fake_urlopen(req, timeout):
            captured.update(json.loads(req.data))
            return response
        with patch.object(server.urllib.request, 'urlopen', side_effect=fake_urlopen):
            server.groq_chat_completion('not-a-real-key', [], 'openai/gpt-oss-120b', 'required')
        self.assertEqual(captured['tool_choice'], 'required')

    def test_falls_back_when_preferred_model_is_permission_blocked(self):
        blocked = urllib.error.HTTPError(
            'https://api.groq.com/openai/v1/chat/completions', 403, 'Forbidden', {},
            io.BytesIO(json.dumps({'error': {'message': 'model denied', 'code': 'model_permission_blocked_project'}}).encode()),
        )
        success = io.BytesIO(json.dumps({'choices': [{'message': {'content': 'ok'}}]}).encode())
        with patch.object(server.urllib.request, 'urlopen', side_effect=[blocked, success]) as open_url:
            choice, model, error = server.groq_chat_completion('not-a-real-key', [], 'openai/gpt-oss-120b')

        self.assertEqual(choice['content'], 'ok')
        self.assertEqual(model, 'openai/gpt-oss-20b')
        self.assertIsNone(error)
        self.assertEqual(open_url.call_count, 2)
        request = open_url.call_args_list[0].args[0]
        self.assertEqual(request.get_header('User-agent'), 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)')

    def test_does_not_hide_a_non_model_permission_403(self):
        forbidden = urllib.error.HTTPError(
            'https://api.groq.com/openai/v1/chat/completions', 403, 'Forbidden', {},
            io.BytesIO(json.dumps({'error': {'message': 'access denied', 'code': 'organization_access_denied'}}).encode()),
        )
        with patch.object(server.urllib.request, 'urlopen', side_effect=forbidden) as open_url:
            choice, _, error = server.groq_chat_completion('not-a-real-key', [], 'openai/gpt-oss-120b')

        self.assertIsNone(choice)
        self.assertEqual(error['status'], 403)
        self.assertEqual(error['code'], 'organization_access_denied')
        self.assertEqual(open_url.call_count, 1)

    def test_identifies_cloudflare_html_403(self):
        error = server.groq_error_info(
            b'<html><title>Cloudflare</title>blocked</html>',
            {'server': 'cloudflare', 'cf-ray': 'abcd1234'},
            403,
        )
        self.assertEqual(error['code'], 'cloudflare_403')
        self.assertEqual(error['cf_ray'], 'abcd1234')


class DailyBudgetTests(unittest.TestCase):
    def setUp(self):
        self.user = {'country':'KR','age_group':'30-44','gender':'female','occupation':'employee','currency':'KRW'}
        self.generated = {'country':'KR','age_group':'30-44','gender':'female','occupation':'employee','currency':'KRW',
            'averages':{'food':500,'transport':0,'housing':400,'shopping':0,'leisure':0},'source':'KOSIS 가계동향조사',
            'source_url':'https://kosis.kr/statHtml/statHtml.do?orgId=101&tblId=DT_TEST','year':2025,'status':'official',
            'fetched_at':datetime.now(timezone.utc).isoformat()}

    def test_daily_budget_uses_matching_gender_and_profile(self):
        with patch.object(server, 'db', return_value=[]), patch.object(server, 'researched_cohort_benchmark', return_value=self.generated):
            budget = server.daily_cohort_budget(self.user, date(2026, 11, 23), 'test-key')
        self.assertEqual(budget['monthly_total'], 500)
        self.assertEqual(budget['amount'], 17)
        self.assertEqual(budget['daily_categories']['food'], round(500/30,2))
        self.assertEqual(budget['status'], 'official')

    def test_daily_budget_uses_the_target_month_length_for_yesterday(self):
        cached={**self.generated,'averages':{'food':837000,'transport':0,'housing':0,'shopping':0,'leisure':0}}
        with patch.object(server, 'db', return_value=[cached]):
            november=server.daily_cohort_budget(self.user,date(2026,11,30))
            december=server.daily_cohort_budget(self.user,date(2026,12,6))
        self.assertEqual(november['amount'],27900)
        self.assertEqual(december['amount'],27000)

    def test_daily_budget_uses_overall_official_stats_when_exact_cohort_is_missing(self):
        overall={**self.generated,'age_group':'전체','gender':'전체','occupation':'전체',
            'income_scope':'국가 전체 가구 통계 (연령·성별·직업 미구분)'}
        with patch.object(server, 'db', return_value=[]), \
             patch.object(server, 'researched_cohort_benchmark', return_value=None), \
             patch.object(server, 'researched_overall_benchmark', return_value=overall):
            budget = server.daily_cohort_budget(self.user, date(2026, 11, 23), 'test-key')
        self.assertEqual(budget['amount'], 17)
        self.assertEqual(budget['scope_label'], '전체 공식 통계 값')
        self.assertEqual(budget['cohort'], '국가 전체 가구')

    def test_daily_budget_without_key_uses_cache_only_and_does_not_call_groq(self):
        with patch.object(server, 'db', return_value=[]), \
             patch.object(server, 'researched_cohort_benchmark') as exact, \
             patch.object(server, 'researched_overall_benchmark') as overall:
            self.assertIsNone(server.daily_cohort_budget(self.user, date(2026, 11, 23), None))
        exact.assert_not_called()
        overall.assert_not_called()

    def test_daily_budget_uses_and_persists_ai_estimate_when_official_data_is_missing(self):
        estimate={**self.generated,'averages':{'food':300000,'transport':120000,'housing':0,'shopping':90000,'leisure':90000},
            'source':'Groq AI 추정','source_url':'','income_scope':'Groq AI 추정 (고정비·주거비 제외)','status':'ai_estimate'}
        writes=[]
        def fake_db(table,method='GET',query=None,payload=None,prefer='return=representation'):
            if method=='POST':writes.append((table,payload));return []
            return []
        with patch.object(server, 'db', return_value=[]), \
             patch.object(server, 'researched_cohort_benchmark', return_value=None), \
             patch.object(server, 'researched_overall_benchmark', return_value=None), \
             patch.object(server, 'estimated_cohort_benchmark', return_value=estimate), \
             patch.object(server,'db',side_effect=fake_db):
            budget=server.daily_cohort_budget(self.user,date(2026,11,23),'test-key')
        self.assertEqual(budget['status'],'ai_estimate')
        self.assertEqual(budget['scope_label'],'AI 추정 값')
        self.assertEqual(budget['amount'],20000)
        self.assertEqual(writes[0][0],'cohort_benchmarks')
        self.assertEqual(writes[0][1]['status'],'ai_estimate')

    def test_ai_estimate_parser_requires_positive_total_and_consistent_categories(self):
        message={'content':json.dumps({'daily_total':12000,'daily_categories':{'food':7000,'transport':2000,'shopping':2000,'leisure':1000}})}
        with patch.object(server,'groq_chat_completion',return_value=(message,'test-model',None)):
            result=server.estimated_cohort_benchmark(self.user,'test-key')
        self.assertEqual(result['status'],'ai_estimate')
        self.assertEqual(result['source_url'],'')
        self.assertEqual(result['income_scope'],'Groq AI 추정 (고정비·주거비 제외)')

    def test_research_rejects_non_official_source_and_mismatched_cohort(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self):
                data={'available':True,'monthly_averages':self_averages,'source':'Statistics','source_url':'https://example.com/table','year':2025,'cohort':'KR · 30-44 · female · employee'}
                return json.dumps({'choices':[{'message':{'content':json.dumps(data)}}]}).encode()
        self_averages={'food':100,'transport':100,'housing':100,'shopping':100,'leisure':100}
        with patch.object(server.urllib.request,'urlopen',return_value=Response()):
            self.assertIsNone(server.researched_cohort_benchmark(self.user,'test-key'))

    def test_overall_research_accepts_verified_official_statistics(self):
        values={'food':100,'transport':50,'housing':200,'shopping':40,'leisure':10}
        response_data={'available':True,'monthly_averages':values,'source':'KOSIS 가계동향조사',
            'source_url':'https://kosis.kr/statHtml/statHtml.do?orgId=101&tblId=DT_TEST','year':2025}
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self): return json.dumps({'choices':[{'message':{'content':json.dumps(response_data,ensure_ascii=False)}}]}).encode()
        def fake_open(request,timeout):
            payload=json.loads(request.data)
            self.assertEqual(payload['tools'],[{'type':'browser_search'}])
            self.assertEqual(payload['tool_choice'],'required')
            self.assertIn('Do not filter by age, gender, occupation, or income',payload['messages'][0]['content'])
            return Response()
        with patch.object(server.urllib.request,'urlopen',side_effect=fake_open):
            result=server.researched_overall_benchmark(self.user,'test-key')
        self.assertEqual(result['averages'],values)
        self.assertEqual(result['age_group'],'전체')
        self.assertTrue(result['income_scope'].startswith('국가 전체 가구 통계'))

    def test_overall_research_rejects_non_official_sources(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self):
                data={'available':True,'monthly_averages':{k:100 for k in server.CATEGORIES},
                    'source':'Stats','source_url':'https://example.com/table','year':2025}
                return json.dumps({'choices':[{'message':{'content':json.dumps(data)}}]}).encode()
        with patch.object(server.urllib.request,'urlopen',return_value=Response()):
            self.assertIsNone(server.researched_overall_benchmark(self.user,'test-key'))

    def test_research_averages_official_income_bands_and_requires_browser_search(self):
        values=[
            {'label':'1분위','monthly_averages':{'food':100,'transport':50,'housing':200,'shopping':40,'leisure':10}},
            {'label':'2분위','monthly_averages':{'food':300,'transport':150,'housing':400,'shopping':80,'leisure':30}},
        ]
        response_data={'available':True,'income_groups':values,'source':'KOSIS 가계동향조사','source_url':'https://kosis.kr/statHtml/statHtml.do?orgId=101&tblId=DT_TEST','year':2025,'cohort':'KR · 30-44 · female · employee'}
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self): return json.dumps({'choices':[{'message':{'content':json.dumps(response_data,ensure_ascii=False)}}]}).encode()
        def fake_open(request,timeout):
            payload=json.loads(request.data)
            self.assertEqual(payload['model'],'openai/gpt-oss-20b')
            self.assertEqual(payload['tools'],[{'type':'browser_search'}])
            self.assertEqual(payload['tool_choice'],'required')
            self.assertIn('한국의 사무직, 여성, 30대 중반',payload['messages'][0]['content'])
            self.assertIn('housing is a fixed cost',payload['messages'][0]['content'])
            return Response()
        with patch.object(server.urllib.request,'urlopen',side_effect=fake_open):
            result=server.researched_cohort_benchmark(self.user,'test-key')
        self.assertEqual(result['averages'],{'food':200,'transport':100,'housing':0,'shopping':60,'leisure':20})
        self.assertIn('1분위, 2분위',result['income_scope'])


class DailySettlementTests(unittest.TestCase):
    def run_settlement(self, hour, existing=None):
        now=datetime(2026,12,7,hour,tzinfo=__import__('zoneinfo').ZoneInfo('Asia/Seoul'))
        class FixedDateTime(datetime):
            @classmethod
            def now(cls,tz=None): return now.astimezone(tz) if tz else now.replace(tzinfo=None)
        writes=[]
        def fake_db(table,method='GET',query=None,payload=None,prefer='return=representation'):
            if method=='GET':
                if table=='expenses':return [
                    {'amount':100,'created_at':'2026-12-06T12:00:00+09:00'},
                    {'amount':999,'created_at':'2026-12-05T12:00:00+09:00'},
                ]
                return []
            writes.append((table,method,payload))
            if table=='daily_settlements':return [] if existing else [payload]
            return []
        user={'id':3,'points':12,'created_at':'2026-01-01T00:00:00+09:00'}
        with patch.object(server,'datetime',FixedDateTime),patch.object(server,'db',side_effect=fake_db),patch.object(server,'daily_cohort_budget',return_value={'amount':28000}):
            server.settle_due_days(user)
        return writes

    def test_does_not_settle_before_five_kst(self):
        self.assertEqual(self.run_settlement(4),[])

    def test_settles_only_yesterday_and_awards_budget_difference_once(self):
        writes=self.run_settlement(5)
        settlement=next(payload for table,method,payload in writes if table=='daily_settlements')
        self.assertEqual(settlement['settlement_date'],'2026-12-06')
        self.assertEqual(settlement['spent'],100)
        self.assertEqual(settlement['points_earned'],27900)
        self.assertTrue(any(table=='users' and payload['points']==27912 for table,_,payload in writes))

    def test_settlement_never_awards_negative_points(self):
        now=datetime(2026,12,7,5,tzinfo=__import__('zoneinfo').ZoneInfo('Asia/Seoul'))
        class FixedDateTime(datetime):
            @classmethod
            def now(cls,tz=None): return now.astimezone(tz) if tz else now.replace(tzinfo=None)
        writes=[]
        def fake_db(table,method='GET',query=None,payload=None,prefer='return=representation'):
            if method=='GET':return [{'amount':500,'created_at':'2026-12-06T12:00:00+09:00'}] if table=='expenses' else []
            writes.append((table,payload))
            return [payload] if table=='daily_settlements' else []
        user={'id':3,'points':12,'created_at':'2026-01-01T00:00:00+09:00'}
        with patch.object(server,'datetime',FixedDateTime),patch.object(server,'db',side_effect=fake_db),patch.object(server,'daily_cohort_budget',return_value={'amount':100}):
            server.settle_due_days(user)
        settlement=next(payload for table,payload in writes if table=='daily_settlements')
        self.assertEqual(settlement['spent'],500)
        self.assertEqual(settlement['points_earned'],0)
        self.assertFalse(any(table=='users' for table,_ in writes))

    def test_existing_yesterday_settlement_does_not_award_points_twice(self):
        writes=self.run_settlement(7,existing=True)
        self.assertFalse(any(table=='users' for table,_,_ in writes))


if __name__ == '__main__':
    unittest.main()


class RoundTwoValidationTests(unittest.TestCase):
    def test_config_rejects_bad_numbers_and_accepts_valid_updates(self):
        with self.assertRaises(ValueError):
            server.validate_game_config_updates(server.DEFAULT_CONFIG, {'quest_xp': float('inf')})
        with self.assertRaises(ValueError):
            server.validate_game_config_updates(server.DEFAULT_CONFIG, {'categories': ['too short']})
        updated=server.validate_game_config_updates(server.DEFAULT_CONFIG, {'quest_xp': 80})
        self.assertEqual(updated['quest_xp'],80)
        self.assertEqual(updated['categories'],server.DEFAULT_CONFIG['categories'])

    def test_first_expense_quest_is_blocked_without_expense(self):
        with patch.object(server,'db',return_value=[]):
            with self.assertRaisesRegex(ValueError,'첫 지출을 기록한 뒤'):
                server.execute_agent_tool('complete_quest',{}, {'id':3,'xp':0}, {'quest':'첫 지출 기록하기','quest_done':False,'config_json':server.DEFAULT_CONFIG})


class HousePurchaseTests(unittest.TestCase):
    def test_rooms_and_pets_accumulate_while_legacy_choice_is_preserved(self):
        choices=server.append_house_purchase({'room':'책방 추가','pet':'고양이'},'room','침실 추가')
        choices=server.append_house_purchase(choices,'pet','강아지')
        self.assertEqual(choices['rooms'],['책방 추가','침실 추가'])
        self.assertEqual(choices['pets'],['고양이','강아지'])
        self.assertEqual(choices['room'],'침실 추가')
        self.assertEqual(choices['pet'],'강아지')
        self.assertEqual(server.append_house_purchase(choices,'interior','바다빛 방')['interior'],'바다빛 방')
