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
import gzip

CN = timezone(timedelta(hours=8))
ENGINE_VERSION = 3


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
            if delay > 3:
                raise DataError(4001, '接口退避中')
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


def preview(histories, directory, now, calculate):
    """预览只展示真实10日序列；不伪造20/60日规则校验和评分。"""
    latest = max((r['day'] for rows in histories.values() for r in completed_rows(rows, now)), default='')
    observed = {}
    for code, original in histories.items():
        info = directory.get(code)
        rows = sorted(completed_rows(original, now), key=lambda r: r['day'])
        if (not info or any(x in info.get('name', '').upper() for x in ('ST', '退')) or
                len(rows) < 3 or rows[-1]['day'] != latest or not rows[-1].get('volume')):
            continue
        m = calculate(rows)
        if abs(m['涨跌序列']) >= 3:
            observed[code] = (rows, m)
    codes = sorted(observed, key=lambda c: (abs(observed[c][1]['涨跌序列']), c), reverse=True)[:20]
    return {'display': codes, 'monitor': codes, 'metrics': {c: observed[c][1] for c in codes},
            'bars': {c: observed[c][0] for c in codes}, 'day': latest or '暂无',
            'names': {c: directory[c]['name'] for c in codes}, 'preview': True,
            'counts': {'universe': len(directory), 'history': len(histories), 'eligible': 0,
                       'signals': len(observed), 'scored': 0, 'chosen': len(codes)}}


class Engine:
    def __init__(self, key, calculate):
        self.client = Client(key)
        self.calculate = calculate
        self.lock = RLock()
        self.state = {'stage': '正在加载全市场代码与日K', 'result': None,
                      'quotes': {}, 'quote_time': None, 'error': '', 'interval': 1,
                      'progress': '', 'started': time.time()}
        self.folder = Path(tempfile.gettempdir()) / ('quant-market-' + hashlib.sha256(key.encode()).hexdigest()[:12])
        self.folder.mkdir(exist_ok=True)
        self.histories = {}
        self.directory = {}
        self.full_ready = False
        self.last_full_attempt = 0
        self.restore()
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

    def restore(self):
        try:
            with gzip.open(self.folder / 'history-cache.json.gz', 'rt', encoding='utf-8') as f:
                data = json.load(f)
            self.histories = data['histories']
            self.directory = data['directory']
            self.full_ready = bool(data.get('full_ready'))
            if self.histories and self.directory:
                result = (screen if self.full_ready else preview)(self.histories, self.directory,
                                                                 datetime.now(CN), self.calculate)
                self.set(result=result, stage='已恢复缓存，正在检查增量')
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def persist(self):
        try:
            target = self.folder / 'history-cache.json.gz'
            temp = self.folder / 'history-cache.tmp.gz'
            with gzip.open(temp, 'wt', encoding='utf-8') as f:
                json.dump({'histories': self.histories, 'directory': self.directory,
                           'full_ready': self.full_ready}, f, ensure_ascii=False)
            temp.replace(target)
        except OSError:
            pass

    def download(self, kind):
        self.set(stage='补齐完整历史日K' if kind == 'daily-k' else '加载最近10交易日日K',
                 progress='正在取得下载地址')
        data = self.client.get('/api/dump/market-dumps/' + kind + '/download-url')
        url = data.get('presigned_url', '')
        if urlparse(url).scheme != 'https':
            raise DataError(5001, '下载链接无效')
        target = self.folder / 'daily.parquet'
        started = time.monotonic()
        maximum_seconds = 240 if kind == 'daily-k' else 90
        parquet = None
        try:
            # 签名URL仅保留在内存，不写日志、错误、仓库。
            with urlopen(url, timeout=20) as response, target.open('wb') as out:
                total = int(response.headers.get('Content-Length', 0)) if hasattr(response, 'headers') else 0
                received = 0
                while chunk := response.read(128 * 1024):
                    out.write(chunk)
                    received += len(chunk)
                    total_label = f' / {total / 1048576:.1f} MB' if total else ' MB'
                    self.set(progress=f'已下载 {received / 1048576:.1f}' + total_label +
                             f' · 用时 {int(time.monotonic()-started)} 秒')
                    if time.monotonic() - started > maximum_seconds:
                        raise DataError(5001, '下载超时，保留已有数据，稍后自动重试')
                if total and received != total:
                    raise DataError(5001, '下载不完整，稍后自动重试')
            import pyarrow.parquet as pq
            cutoff = int((datetime.now(CN) - timedelta(days=130)).timestamp() * 1000)
            import pyarrow.compute as pc
            updates = {}
            parquet = pq.ParquetFile(target)
            processed = 0
            self.set(stage='解析全市场日K', progress='开始分批解析')
            for batch in parquet.iter_batches(batch_size=65536,
                    columns=['thscode', 'date_ms', 'close_price', 'volume', 'turnover']):
                processed += batch.num_rows
                self.set(progress=f'已解析 {processed:,} / {parquet.metadata.num_rows:,} 行')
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
        except Exception as exc:
            # 只记录错误类型，不泄露签名URL或鉴权头。
            kind_name = type(exc).__name__
            raise DataError(5001, '日K下载或解析失败（' + kind_name + '），稍后自动重试') from None
        finally:
            if parquet is not None:
                parquet.close()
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
        self.download('daily-k-10d')
        if not self.full_ready:
            result = preview(self.histories, self.directory, datetime.now(CN), self.calculate)
            self.set(result=result, stage='10日预览已就绪，正在补齐完整历史', error='')
            self.persist()
            if self.last_full_attempt and time.monotonic() - self.last_full_attempt < 900:
                self.set(stage='10日预览可用，完整历史等待重试', progress='下载失败后间隔15分钟重试')
                return
            self.last_full_attempt = time.monotonic()
            self.download('daily-k')
            self.full_ready = True
        self.set(stage='按固定规则扫描全市场')
        result = screen(self.histories, self.directory, datetime.now(CN), self.calculate)
        self.set(stage='全市场扫描完成', result=result, error='', progress='')
        self.persist()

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
                        self.set(quotes=rows, quote_time=data['timestamp'], quote_error='', quote_source='同花顺行情快照')
                self.set(interval=self.client.interval)
            except Exception as exc:
                self.set(quote_error=exc.message if isinstance(exc, DataError) else '报价连接暂不可用',
                         interval=self.client.interval)
            now = datetime.now(CN)
            active = now.weekday() < 5 and ('09:30' <= now.strftime('%H:%M') <= '11:30' or
                                          '13:00' <= now.strftime('%H:%M') <= '15:00')
            state=self.view()
            age=(now.timestamp()*1000-(state['quote_time'] or 0))/1000
            if codes and (not state['quote_time'] or state.get('quote_error') or (active and age>15)):
                try:
                    from stock_detail import public_quotes
                    extra, timestamp=public_quotes(codes)
                    if extra and timestamp and timestamp>(state['quote_time'] or 0):
                        self.set(quotes=extra, quote_time=timestamp, quote_source='腾讯财经补充报价', quote_error='')
                except Exception:
                    pass
            self.set(quote_checked=now.strftime('%Y-%m-%d %H:%M:%S'))
            public_active=self.view().get('quote_source')=='腾讯财经补充报价'
            self.set(quote_poll=1 if public_active else self.client.interval)
            time.sleep(1 if not codes else (1 if public_active else max(1,self.client.interval)) if active else 60)
