"""服务器共享的全市场规则扫描与报价轮询，不依赖用户自选。"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Thread, RLock
from urllib.request import Request, urlopen
from urllib.parse import urlencode, urlparse
from urllib.error import HTTPError
import hashlib
import json
import tempfile
import time

CN = timezone(timedelta(hours=8))


class DataError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, str(message)
        super().__init__(f"{code}: {message}")


class Client:
    def __init__(self, key):
        self.key = key
        self.next_allowed = 0
        self.interval = 1
        self.daily_until = 0
        self.lock = RLock()

    def get(self, path, params=None):
        # 全局串行节流，多个访客共用同一账号的退避状态。
        with self.lock:
            if time.time() < self.daily_until:
                raise DataError(4001, "daily_limited")
            delay = self.next_allowed - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            req = Request('https://fuyao.aicubes.cn' + path + '?' + urlencode(params or {}),
                          headers={'X-api-key': self.key})
            try:
                with urlopen(req, timeout=20) as response:
                    body = json.load(response)
            except HTTPError as exc:
                try:
                    body = json.load(exc)
                except Exception:
                    body = {'code': exc.code, 'message': '服务暂不可用'}
            except Exception:
                self.next_allowed = time.monotonic() + 10
                raise DataError(5001, '网络连接暂不可用') from None
            self.next_allowed = time.monotonic() + self.interval
            if body.get('code') != 0:
                code, message = body.get('code'), str(body.get('message', '接口异常'))
                if 'daily_limited' in message:
                    tomorrow = datetime.now(CN).date() + timedelta(days=1)
                    self.daily_until = datetime.combine(tomorrow, datetime.min.time(), CN).timestamp()
                elif code == 4001 or code == 429:
                    self.interval = min(60, max(3, self.interval * 2))
                    self.next_allowed = time.monotonic() + self.interval
                elif code in (2001, 2003, 2004):
                    self.next_allowed = time.monotonic() + 300
                raise DataError(code, message)
            return body.get('data') or {}


def completed_rows(rows, now):
    today = now.date().isoformat()
    # 日 K 只用完成交易日，盘中实时条件由报价另行计算。
    return [row for row in rows if row['day'] < today or
            (row['day'] == today and now.hour >= 15)]


def screen(histories, directory, now, calculate):
    eligible, metrics, signal_codes = {}, {}, []
    latest = max((row['day'] for values in histories.values()
                  for row in completed_rows(values, now)), default='')
    counts = {'universe': len(directory), 'history': len(histories), 'eligible': 0,
              'signals': 0, 'scored': 0, 'chosen': 0}
    for code, original in histories.items():
        info = directory.get(code)
        if not info or any(x in info.get('name', '').upper() for x in ('ST', '退')):
            continue
        rows = sorted(completed_rows(original, now), key=lambda row: row['day'])
        if (len(rows) < 60 or rows[-1]['day'] != latest or
                not rows[-1].get('volume') or rows[-1]['volume'] <= 0):
            continue
        listed = info.get('list_date')
        if not listed or listed[:10] > (now.date() - timedelta(days=60)).isoformat():
            continue
        amounts = [row.get('turnover') for row in rows[-20:]]
        if any(x is None for x in amounts) or sum(amounts) / 20 < 1e8:
            continue
        eligible[code] = rows
        m = calculate(rows)
        metrics[code] = m
        # 规则池：3日及以上连涨/连跌，或价格上穿MA20且均量比>=1.2。
        crossed = (m['MA20'] is not None and rows[-1]['close'] > m['MA20'] >= rows[-2]['close']
                   and m['量比5/20'] is not None and m['量比5/20'] >= 1.2)
        if abs(m['涨跌序列']) >= 3 or crossed:
            signal_codes.append(code)
    counts['eligible'], counts['signals'] = len(eligible), len(signal_codes)
    ranked = sorted([c for c in signal_codes if metrics[c]['分数'] is not None],
                    key=lambda c: (metrics[c]['分数'], metrics[c]['20日涨幅'] or 0, c), reverse=True)
    chosen = [c for c in ranked if metrics[c]['分数'] >= 60][:20]
    counts['scored'] = sum(metrics[c]['分数'] >= 60 for c in ranked)
    counts['chosen'] = len(chosen)
    # 展示集由规则产生；保留两侧榜单，盯盘只跟踪入选Top20。
    falling = sorted([c for c in signal_codes if metrics[c]['涨跌序列'] <= -3],
                     key=lambda c: metrics[c]['涨跌序列'])[:6]
    rising = sorted([c for c in signal_codes if metrics[c]['涨跌序列'] >= 3],
                    key=lambda c: metrics[c]['涨跌序列'], reverse=True)[:6]
    display = list(dict.fromkeys(chosen + falling + rising))
    return {'display': display, 'monitor': chosen, 'metrics': {c: metrics[c] for c in display},
            'bars': {c: eligible[c] for c in display}, 'counts': counts,
            'day': max((r[-1]['day'] for r in eligible.values()), default='暂无'),
            'names': {c: directory[c]['name'] for c in display}}


class Engine:
    def __init__(self, key, calculate):
        self.client = Client(key)
        self.calculate = calculate
        self.lock = RLock()
        self.state = {'stage': '正在加载全市场代码与日K', 'result': None,
                      'quotes': {}, 'quote_time': None, 'error': '', 'interval': 1}
        self.folder = Path(tempfile.gettempdir()) / ('quant-market-' + hashlib.sha256(key.encode()).hexdigest()[:12])
        self.folder.mkdir(exist_ok=True)
        self.histories = {}
        self.directory = {}
        self.active_until = time.monotonic() + 60
        Thread(target=self.scan_loop, daemon=True).start()
        Thread(target=self.quote_loop, daemon=True).start()

    def view(self):
        with self.lock:
            return dict(self.state)

    def touch(self):
        self.active_until = time.monotonic() + 60

    def set(self, **changes):
        with self.lock:
            self.state.update(changes)

    def download(self, kind):
        self.set(stage='首次全市场日K建库，下载中' if kind == 'daily-k' else '更新全市场最近10交易日日K')
        data = self.client.get('/api/dump/market-dumps/' + kind + '/download-url')
        url = data.get('presigned_url', '')
        if urlparse(url).scheme != 'https':
            raise DataError(5001, '下载链接无效')
        target = self.folder / 'daily.parquet'
        try:
            # 签名URL仅保留在内存，不写日志、错误、仓库。
            with urlopen(url, timeout=90) as response, target.open('wb') as out:
                while chunk := response.read(1024 * 1024):
                    out.write(chunk)
            import pyarrow.parquet as pq
            cutoff = int((datetime.now(CN) - timedelta(days=130)).timestamp() * 1000)
            import pyarrow.compute as pc
            updates = {}
            for batch in pq.ParquetFile(target).iter_batches(batch_size=65536,
                    columns=['thscode', 'date_ms', 'close_price', 'volume', 'turnover']):
                filtered = batch.filter(pc.greater_equal(batch.column('date_ms'), cutoff))
                for row in filtered.to_pylist():
                    code = str(row['thscode'])[:6]
                    close = row['close_price']
                    if close is None or close <= 0:
                        continue
                    day = datetime.fromtimestamp(row['date_ms'] / 1000, CN).date().isoformat()
                    updates.setdefault(code, {})[day] = {'day': day, 'close': float(close),
                        'volume': row['volume'], 'turnover': row['turnover']}
            for code, rows in updates.items():
                merged = {r['day']: r for r in self.histories.get(code, [])}
                merged.update(rows)
                self.histories[code] = sorted(merged.values(), key=lambda r: r['day'])[-90:]
        except DataError:
            raise
        except Exception:
            raise DataError(5001, '全市场日K下载或解析失败') from None
        finally:
            target.unlink(missing_ok=True)

    def scan_once(self):
        if not self.directory:
            for offset in range(0, 20000, 1000):
                data = self.client.get('/api/meta/tickers/list',
                    {'asset_type': 'a-share', 'limit': 1000, 'offset': offset})
                rows = data.get('item') or []
                for item in rows:
                    if item.get('ticker') and item.get('thscode'):
                        self.directory[item['ticker']] = item
                if len(rows) < 1000:
                    break
            if not self.directory:
                raise DataError(3002, '未取得全市场股票目录')
        self.download('daily-k' if not self.histories else 'daily-k-10d')
        self.set(stage='按固定规则扫描全市场')
        result = screen(self.histories, self.directory, datetime.now(CN), self.calculate)
        self.set(stage='全市场扫描完成', result=result, error='')

    def scan_loop(self):
        while True:
            if time.monotonic() > self.active_until:
                time.sleep(10)
                continue
            try:
                self.scan_once()
                time.sleep(300)
            except Exception as exc:
                message = exc.message if isinstance(exc, DataError) else '全市场数据连接失败'
                self.set(stage='保留最近有效扫描' if self.view()['result'] else '等待全市场数据',
                         error=message)
                time.sleep(60)

    def quote_loop(self):
        while True:
            if time.monotonic() > self.active_until:
                time.sleep(5)
                continue
            state = self.view()
            result = state['result']
            try:
                codes = result['monitor'] if result else []
                if codes:
                    data = self.client.get('/api/a-share/prices/snapshot',
                        {'thscodes': ','.join(self.directory[c]['thscode'] for c in codes)})
                    items = data.get('item') or []
                    rows = {x['ticker']: {'price': x.get('last_price'),
                            'pct': x.get('price_change_ratio_pct'), 'volume': x.get('volume'),
                            'turnover': x.get('turnover')} for x in items if x.get('ticker')}
                    if rows and data.get('timestamp'):
                        self.set(quotes=rows, quote_time=data['timestamp'], quote_error='')
                self.set(interval=self.client.interval)
            except Exception as exc:
                self.set(quote_error=exc.message if isinstance(exc, DataError) else '报价连接暂不可用',
                         interval=self.client.interval)
            now = datetime.now(CN)
            active = now.weekday() < 5 and ('09:30' <= now.strftime('%H:%M') <= '11:30' or
                                          '13:00' <= now.strftime('%H:%M') <= '15:00')
            time.sleep(1 if not codes else max(1, self.client.interval) if active else 60)
