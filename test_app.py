import sys, unittest
from pathlib import Path
from datetime import datetime,date,timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import app
from streamlit.testing.v1 import AppTest
NOW=datetime(2026,12,21,12,tzinfo=app.BEIJING)
def bars(*args):
    return [NS(timestamp=NOW-timedelta(days=100-i),close=100+i) for i in range(100)]
class Checks(unittest.TestCase):
    def setUp(self):
        app.st.cache_data.clear()
        self.catalog_patch=patch.object(app,'load_catalog',return_value=({**dict(app.ETFS),'510300':'沪深300ETF'},None))
        self.catalog_patch.start()
        self.addCleanup(self.catalog_patch.stop)
        self.names_patch=patch.object(app,'directory',return_value=dict(app.ETFS))
        self.lookup_patch=patch.object(app,'lookup',return_value=({'name':'沪深300ETF','funds':[]},None))
        self.names_patch.start();self.lookup_patch.start()
        self.addCleanup(self.names_patch.stop);self.addCleanup(self.lookup_patch.stop)
    def test_defaults(self):
        self.assertEqual([c for c,n in app.ETFS],['159526','159583','588170','159506','518850','515450'])
    def test_chart_selection_persists_and_clears(self):
        options={'xAxis':{'data':['2026-12-21','2026-12-22','2026-12-23']},
                 'series':[{'name':'A','data':[0,2,3]},{'name':'B','data':[0,None,4]}]}
        state={}
        def event(*pairs):
            return NS(selection=NS(selected=[{'series_index':s,'data_indices':[i]} for s,i in pairs]))
        self.assertEqual(app.selected_chart_date(event(),options,state),'2026-12-23')
        self.assertEqual(app.selected_chart_date(event((0,1)),options,state),'2026-12-22')
        self.assertEqual(app.selected_chart_date(event((0,1)),options,state),'2026-12-22')
        html=app.chart_detail_html(options,'2026-12-22')
        self.assertIn('+2.00%',html)
        self.assertIn('—',html)
        self.assertEqual(html.count('chart-detail-row'),2)
        self.assertEqual(app.selected_chart_date(event((0,1),(1,0)),options,state),'2026-12-21')
        self.assertEqual(app.selected_chart_date(event(),options,state),'2026-12-23')
    def test_lunch_weekend_and_previous_close(self):
        q=NS(code='159526',timestamp=NOW.replace(hour=11,minute=30),last=110,prev_close=100)
        with patch.object(app,'market_now',return_value=NOW),patch.object(app,'get_etf_quotes',return_value=[q]):
            values,errors=app.load_realtime(('159526',),NOW.date())
            self.assertAlmostEqual(values['159526']['pct'],10)
            self.assertIn('11:30',values['159526']['stamp'])
        app.load_realtime.clear()
        friday=NOW-timedelta(days=3)
        q.timestamp=friday.replace(hour=15,minute=0)
        q.prev_close=None
        with patch.object(app,'market_now',return_value=NOW-timedelta(days=1)),patch.object(app,'get_etf_quotes',return_value=[q]),patch.object(app,'previous_daily_close',return_value=100) as prev:
            values,_=app.load_realtime(('159526',),NOW.date())
            self.assertAlmostEqual(values['159526']['pct'],10)
            prev.assert_called_once_with('159526',friday.date())
    def test_fallback(self):
        points=[('2026-12-17',100),('2026-12-18',110),('2026-12-21',120)]
        snap=app.choose_snapshot(None,None,points,NOW)
        self.assertAlmostEqual(snap['pct'],10)
        self.assertIn('2026-12-18',snap['stamp'])
        saved={'stamp':NOW.replace(hour=11,minute=30).isoformat(),'pct':12,'price':123,'source':'行情'}
        self.assertEqual(app.choose_snapshot(None,saved,points,NOW),saved)
    def test_ui(self):
        quotes=[NS(code=c,timestamp=NOW.replace(hour=11,minute=30),last=110,prev_close=100) for c,n in app.ETFS]
        with patch.object(app,'market_now',return_value=NOW),patch.object(app,'get_etf_history',side_effect=bars),patch.object(app,'get_etf_quotes',return_value=quotes),patch('streamlit.echarts_chart',wraps=app.st.echarts_chart) as chart:
            at=AppTest.from_string('import app;app.main()').run(timeout=30)
            self.assertFalse(at.exception)
            self.assertEqual(at.radio[0].value,'近1月')
            self.assertEqual(chart.call_args.args[0]['yAxis']['axisLabel']['formatter'],'%.2f%%')
            self.assertTrue(any(m.HasField('auto_rerun') and m.auto_rerun.interval==3 for m in at._last_run_msgs))
            at.radio[0].set_value('近3月').run()
            self.assertEqual(len(chart.call_args.args[0]['xAxis']['data']),61)
            at.selectbox(key='etf_search').select('510300').run()
            at.button(key='add_etf_submit').click().run()
            self.assertFalse(at.exception)
            self.assertEqual(len(at.session_state['etf_items']),7)
            at.multiselect(key='etf_visible').set_value(['510300']).run()
            self.assertFalse(at.exception)
            self.assertEqual(at.session_state['etf_visible'],['510300'])
            self.assertFalse(any(b.label == '移除' for b in at.button))
            fresh=AppTest.from_string('import app;app.main()')
            fresh.query_params['watchlist']=at.query_params['watchlist']
            fresh.run(timeout=30)
            self.assertEqual(fresh.session_state['etf_items'],at.session_state['etf_items'])
            at.multiselect(key='etf_visible').set_value([]).run()
            self.assertTrue(at.info)
    def test_source_timestamp_label(self):
        snap={'pct':1,'price':101,'stamp':'2026-12-21T11:30:02+08:00','source':'行情'}
        self.assertEqual(app.quote_time_label({'a':snap}), '12-21 11:30:02')
        self.assertEqual(app.quote_time_label({}), '等待行情')
        html=app.table_html((('a','测试'),),{'a':{'近1月':1,'近3月':2}},{'a':snap})
        self.assertIn('11:30:02',html)

    def test_fund_selection_restore(self):
        with patch.object(app,'get_etf_history',side_effect=bars),patch.object(app,'get_etf_quotes',return_value=[]):
            at=AppTest.from_string('import app;app.main()').run(timeout=30)
            self.assertEqual(at.selectbox(key='fund_choice_159526').value,'024620')
            at.selectbox(key='fund_choice_159526').select('024619').run()
            at.button(key='add_etf_submit').click().run()
            self.assertFalse(at.exception)
            fresh=AppTest.from_string('import app;app.main()')
            fresh.query_params['watchlist']=at.query_params['watchlist']
            fresh.run(timeout=30)
            self.assertEqual(fresh.selectbox(key='fund_choice_159526').value,'024619')
            self.assertEqual(fresh.session_state['etf_funds']['159526'],'024619')

    def test_strict_identity_matching(self):
        from fund_metadata import normalize
        self.assertEqual(normalize('嘉实中证机器人交易型开放式指数证券投资基金发起式联接基金'),'嘉实中证机器人ETF')
        self.assertNotEqual(normalize('天弘中证机器人ETF联接'),normalize('嘉实中证机器人ETF'))

    def test_html_escaping(self):
        h={'510300':{'近1月':1,'近3月':-2}}
        html=app.table_html((('510300','<script>'),),h,{})
        self.assertNotIn('<script>',html)
        self.assertIn('&lt;script&gt;',html)
if __name__=='__main__':unittest.main(verbosity=2)
