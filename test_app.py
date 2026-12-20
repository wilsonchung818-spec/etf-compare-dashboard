import sys
from pathlib import Path
from datetime import date, datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch
import unittest
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import app
from streamlit.testing.v1 import AppTest

TODAY = date(2026, 12, 21)
def bars(n=60, end=TODAY):
    return [NS(timestamp=datetime.combine(end-timedelta(days=n-1-i), datetime.min.time()), close=100+i) for i in range(n)]

class Checks(unittest.TestCase):
    def setUp(self):
        app.st.cache_data.clear()

    def test_sessions(self):
        for hour, minute, active in [(9,29,False),(9,30,True),(11,30,True),(11,31,False),(12,0,False),(13,0,True),(15,0,True),(15,1,False)]:
            self.assertEqual(app.is_trading_time(datetime(2026,12,21,hour,minute)),active)
        self.assertFalse(app.is_trading_time(datetime(2026,12,20,10)))

    def test_add_rename_remove_and_bookmark(self):
        with patch.object(app,'get_etf_history',return_value=bars(100,date.today())), patch.object(app,'is_trading_time',return_value=False), patch('streamlit.echarts_chart',wraps=app.st.echarts_chart) as chart:
            at=AppTest.from_string('import app; app.main()').run(timeout=30)
            at.text_input(key='new_etf_code').set_value('510300')
            at.text_input(key='new_etf_name').set_value('我的自选名称')
            at.button(key='add_etf_submit').click().run(timeout=30)
            self.assertEqual(len(at.exception),0)
            self.assertEqual(len(at.dataframe[0].value),7)
            at.text_input(key='new_etf_name').set_value('修改后的名称')
            at.button(key='add_etf_submit').click().run(timeout=30)
            self.assertEqual(len(at.exception),0)
            self.assertEqual(len(at.dataframe[0].value),7)
            self.assertEqual(at.dataframe[0].value.iloc[-1]['ETF名称'],'修改后的名称')
            at.selectbox[0].select('512480').run()
            at.button(key='remove_etf').click().run(timeout=30)
            self.assertEqual(len(at.exception),0)
            self.assertNotIn('512480',list(at.dataframe[0].value['代码']))
            at.multiselect(key='etf_visible').set_value(['510300']).run(timeout=30)
            self.assertEqual(len(at.exception),0)
            self.assertEqual(len(at.dataframe[0].value),1)
            saved=at.query_params['watchlist']
            fresh=AppTest.from_string('import app; app.main()')
            fresh.query_params['watchlist']=saved
            fresh.run(timeout=30)
            self.assertEqual(len(fresh.exception),0)
            self.assertEqual(list(fresh.dataframe[0].value['代码']),['510300'])
            fresh.multiselect(key='etf_visible').set_value([]).run(timeout=30)
            self.assertEqual(len(fresh.exception),0)
            self.assertEqual(len(fresh.dataframe),0)
            self.assertTrue(fresh.info)

    def test_watchlist_errors_and_empty(self):
        import json
        for value in ['broken','[]',json.dumps({'items':[['abc','bad']]}),json.dumps({'items':[['510300','A'],['510300','B']]}),json.dumps({'items':[], 'visible':['510300']})]:
            with self.assertRaises(ValueError): app.parse_watchlist(value)
        self.assertEqual(app.parse_watchlist('{"items":[],"visible":[]}'),([],[]))
        self.assertEqual(app.market_now().utcoffset(),timedelta(hours=8))

    def test_window_and_math(self):
        with patch.object(app,'get_etf_history',side_effect=[bars(19),bars(24)]) as api:
            result=app.fetch_window('512480',TODAY,20,30)
            self.assertEqual(len(result),20)
            self.assertEqual(date.fromisoformat(api.call_args_list[0].args[1])-date.fromisoformat(api.call_args_list[1].args[1]),timedelta(days=10))
            self.assertAlmostEqual(app.interval_return(result),(123/104-1)*100)

    def test_prev_close(self):
        with patch.object(app,'get_etf_history',return_value=bars(5)):
            self.assertEqual(app.previous_close(NS(pre_close=90,prev_close=91),'512480',TODAY),90)
            self.assertEqual(app.previous_close(NS(prev_close=91),'512480',TODAY),91)
            self.assertEqual(app.previous_close(NS(),'512480',TODAY),103)
        app.previous_daily_close.clear()
        with patch.object(app,'get_etf_history',return_value=bars(5,TODAY-timedelta(days=1))):
            self.assertEqual(app.previous_close(NS(),'512480',TODAY),104)

    def test_batch_partial_failure(self):
        with patch.object(app,'get_etf_quotes',return_value=[NS(code='512480',last=110,prev_close=100),None]):
            values,errors,prices,fetched_at=app.load_realtime(('512480','515880'),TODAY)
            self.assertAlmostEqual(values['512480'],10)
            self.assertIsNone(values['515880'])
            self.assertIn('515880',errors[0])
            self.assertEqual(prices['512480'],110)
            self.assertIsNone(prices['515880'])

    def test_live_curve_and_session_gating(self):
        history = {code: {'近1月': 20, '近3月': 20, '日线': {
            label: [('2026-12-17',100),('2026-12-18',120)]
            for label in ('近1月','近3月')}} for code,_ in app.ETFS}
        with patch.object(app,'load_history',return_value=(history,[])), patch.object(app,'is_trading_time',return_value=True) as trading, patch.object(app,'get_etf_quotes',return_value=[NS(code=c,last=132,prev_close=120) for c,_ in app.ETFS]) as api, patch('streamlit.echarts_chart',wraps=app.st.echarts_chart) as chart:
            at=AppTest.from_string('import app; app.main()').run(timeout=30)
            self.assertEqual(len(at.exception),0)
            self.assertEqual(set(at.dataframe[0].value['实时(%)']),{'10.00'})
            spec=chart.call_args.args[0]
            self.assertAlmostEqual(spec['series'][0]['data'][-1],32)
            self.assertEqual(spec['xAxis']['data'][-1],date.today().isoformat())
            self.assertTrue(any(m.HasField('auto_rerun') and m.auto_rerun.interval==30 for m in at._last_run_msgs))
            at.button[0].click().run(timeout=30)
            self.assertEqual(api.call_count,1)  # 30秒缓存内复用批量请求。
            trading.return_value=False
            at.button[0].click().run(timeout=30)
            self.assertEqual(api.call_count,1)  # 午休/收盘后不再请求报价。
            self.assertEqual(set(at.dataframe[0].value['实时(%)']),{'—'})
            self.assertEqual(chart.call_args.args[0]['xAxis']['data'][-1],'2026-12-18')

    def test_page_success_and_failure(self):
        for fail in (False,True):
            app.st.cache_data.clear()
            def history(*args, **kwargs):
                if fail: raise RuntimeError('test unavailable')
                return bars(100, date.today())
            with patch('ashare_data.get_etf_history',side_effect=history), patch('ashare_data.get_etf_quotes',return_value=[]), patch('streamlit.echarts_chart', wraps=app.st.echarts_chart) as chart_call:
                at=AppTest.from_file(str(ROOT/'app.py')).run(timeout=30)
                self.assertEqual(len(at.exception),0)
                self.assertEqual(len(at.dataframe[0].value),6)
                self.assertEqual(list(at.dataframe[0].value['代码']),[c for c,_ in app.ETFS])
                spec = chart_call.call_args.args[0]
                self.assertEqual(len(spec['series']),6)
                self.assertTrue(all(line['type']=='line' for line in spec['series']))
                if not fail:
                    self.assertEqual(len(spec['xAxis']['data']),60)
                    for line in spec['series']:
                        self.assertEqual(line['data'][0],0)
                        self.assertAlmostEqual(line['data'][-1],(199/140-1)*100)
                    at.radio[0].set_value('近1月').run(timeout=30)
                    spec = chart_call.call_args.args[0]
                    self.assertEqual(len(spec['xAxis']['data']),20)
                    self.assertAlmostEqual(spec['series'][0]['data'][-1],(199/180-1)*100)
                if not app.is_trading_time(datetime.now()):
                    self.assertEqual(set(at.dataframe[0].value['实时(%)']), {'—'})
                if fail: self.assertTrue(at.warning)
                at.button[0].click().run(timeout=30)
                self.assertEqual(len(at.exception),0)

if __name__=='__main__': unittest.main(verbosity=2)
