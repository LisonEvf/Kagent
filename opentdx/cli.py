import json
import time
import unicodedata
from contextlib import contextmanager
from datetime import date as Date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import click

from opentdx.tdxClient import TdxClient
from opentdx.client import MacStandardClient, MacExtendedClient
from opentdx.const import ADJUST, EX_MARKET, MARKET, PERIOD, BOARD_TYPE, EX_BOARD_TYPE


def _json_default(obj):
    if isinstance(obj, (datetime, Date)):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    if hasattr(obj, 'value'):
        return obj.value
    return str(obj)


def _output(result, json_fmt):
    if json_fmt:
        click.echo(json.dumps(result, default=_json_default, ensure_ascii=False))
    elif isinstance(result, list):
        if result and isinstance(result[0], dict):
            import pandas as pd  # 惰性导入，避免 CLI 启动加载 pandas
            click.echo(pd.DataFrame(result).to_string())
        else:
            click.echo(str(result))
    elif isinstance(result, dict):
        import pandas as pd
        click.echo(pd.DataFrame([result]).to_string())
    else:
        click.echo(str(result))


def _parse_market(s: str):
    try:
        return getattr(MARKET, s.upper())
    except AttributeError:
        try:
            return getattr(EX_MARKET, s.upper())
        except AttributeError:
            raise click.BadParameter(f"无效市场: {s}")


def _parse_period(s: str):
    try:
        return getattr(PERIOD, s.upper())
    except AttributeError:
        raise click.BadParameter(f"无效周期: {s}")


def _parse_adjust(s: str):
    try:
        return getattr(ADJUST, s.upper())
    except AttributeError:
        raise click.BadParameter(f"无效复权: {s}")


def _parse_date_option(s: str | None):
    if not s:
        return None
    try:
        return Date.fromisoformat(s)
    except ValueError as exc:
        raise click.BadParameter("日期格式应为 YYYY-MM-DD") from exc


def _parse_codes(s: str):
    """解析 'SZ 000001,SH 600000' 格式"""
    pairs = []
    parts = [p.strip() for p in s.split(',')]
    for part in parts:
        tokens = part.split()
        if len(tokens) != 2:
            raise click.BadParameter(f"格式应为 'MARKET CODE,...' 如 'SZ 000001,SH 600000'")
        pairs.append((_parse_market(tokens[0]), tokens[1]))
    return pairs


@click.group()
def cli():
    """OpenTDX - TDX stock data client CLI"""
    pass


# ==================== 市场异动监控（mm 命令） ====================

def is_trading_time() -> bool:
    """判断当前是否为 A 股交易时间（基于中国时区：上午 9:15-11:35 / 下午 12:55-15:05）。"""
    china_tz = ZoneInfo("Asia/Shanghai")
    now = datetime.now(china_tz).time()

    morning_start = datetime.strptime("09:15:00", "%H:%M:%S").time()
    morning_end = datetime.strptime("11:35:00", "%H:%M:%S").time()
    afternoon_start = datetime.strptime("12:55:00", "%H:%M:%S").time()
    afternoon_end = datetime.strptime("15:05:00", "%H:%M:%S").time()

    return (morning_start <= now <= morning_end) or (afternoon_start <= now <= afternoon_end)


@contextmanager
def _mac_quotation_client():
    """macQuotationClient 上下文管理器（自动连接/释放）"""
    client = MacStandardClient()
    try:
        client.connect()
        yield client
    finally:
        client.disconnect()


def get_display_width(text: str) -> int:
    """计算字符串显示宽度（中文字符算 2，英文字符算 1）。"""
    return sum(2 if unicodedata.east_asian_width(c) in ('F', 'W', 'A') else 1 for c in text)


def pad_string(text: str, target_width: int, align: str = 'left') -> str:
    """按显示宽度填充字符串（left/right/center；其他 align 返回原样）。"""
    padding_needed = target_width - get_display_width(text)
    if padding_needed <= 0:
        return text
    if align == 'right':
        return ' ' * padding_needed + text
    if align == 'center':
        left_padding = padding_needed // 2
        return ' ' * left_padding + text + ' ' * (padding_needed - left_padding)
    if align == 'left':
        return text + ' ' * padding_needed
    return text


def run_market_monitor(interval: int = 3, count: int = 1000, split: bool = True, search: str = ""):
    """运行市场异动监控（mm 命令主体，Ctrl+C 退出）。"""
    markets = [MARKET.SH, MARKET.SZ, MARKET.BJ]
    market_prefix = {MARKET.SH: "SH", MARKET.SZ: "SZ", MARKET.BJ: "BJ"}
    last_indices = {market: 0 for market in markets}
    wait_time = interval

    try:
        with _mac_quotation_client() as client:
            click.echo(click.style("=" * 80, fg='cyan', bold=True))
            click.echo(click.style("市场异动监控系统启动,建议结合其他指标进行判断", fg='green', bold=True))
            click.echo(f"刷新间隔: {interval}秒 | 每次获取: {count}条记录/市场")
            click.echo(click.style("=" * 80, fg='cyan', bold=True))
            click.echo()
            time.sleep(1.5)

            while True:
                try:
                    all_data = []
                    has_more_data = False

                    for market in markets:
                        try:
                            start_index = last_indices[market]
                            fetch_count = 50000 if start_index == 0 else count
                            monitor_data = client.get_market_monitor(market, start=start_index, count=fetch_count)
                            if not monitor_data:
                                continue
                            if len(monitor_data) >= fetch_count:
                                has_more_data = True
                            for item in monitor_data:
                                item['_market_prefix'] = market_prefix[market]
                                all_data.append(item)
                            last_indices[market] += len(monitor_data)
                        except Exception as e:
                            click.echo(click.style(f"【{market_prefix[market]}】获取数据失败: {str(e)}", fg='red'))

                    all_data.sort(key=lambda x: x.get('time'), reverse=False)

                    if all_data:
                        for item in all_data:
                            code = item.get('code', 'N/A')
                            name = item.get('name', 'N/A')
                            desc = item.get('desc', 'N/A').replace(' ', '')
                            prefix = item.get('_market_prefix', '')
                            code_field = f"{prefix}.{code}"
                            if search:
                                search_lower = search.lower()
                                if not (search_lower in code_field.lower() or search_lower in name.lower()
                                        or search_lower in desc.lower()):
                                    continue

                            value = item.get('value', 'N/A')
                            t = item.get('time', None)
                            time_str = t.strftime('%H:%M:%S') if t else 'N/A'
                            v2 = item.get('v2', 0)
                            v3 = item.get('v3', 0)
                            value_styled = value

                            desc_color = None
                            desc_bold = False
                            if '涨停' in desc or '主力买入' in desc:
                                desc_color, desc_bold = 'red', True
                                if '主力买入' in desc and v3 > 1000000:
                                    value_styled = click.style(value, fg='red', bold=True)
                            elif '跌停' in desc or '主力卖出' in desc:
                                desc_color, desc_bold = 'green', True
                                if '主力卖出' in desc and v3 > 1000000:
                                    value_styled = click.style(value, fg='green', bold=True)
                            elif '区间放量' in desc:
                                desc_color, desc_bold = 'yellow', True
                                if v2 > 10:
                                    value_styled = click.style(value, fg='yellow', bold=True)

                            desc_styled = click.style(pad_string(desc, 10, 'left'), fg=desc_color, bold=desc_bold) if desc_color else pad_string(desc, 10, 'left')
                            click.echo(f"  {click.style(f'[{time_str}]', fg='blue')} "
                                       f"{click.style(pad_string(code_field, 10, 'left'), fg='white', bold=True)} "
                                       f"{pad_string(name, 10, 'left')} | {desc_styled} | {value_styled}")

                    trade_txt = "盘后" if (not all_data and not is_trading_time()) else "盘中"
                    if split:
                        click.echo()
                        click.echo(click.style("=" * 80, fg='cyan'))

                    if has_more_data:
                        wait_time = 0.1
                        click.echo(click.style(f"检测到更多数据，{wait_time}秒后继续刷新... (按 Ctrl+C 退出)", fg='yellow'))
                    else:
                        wait_time = max(wait_time, 0.1)
                        if split:
                            current_time = datetime.now(ZoneInfo("Asia/Shanghai")).strftime('%H:%M:%S')
                            click.echo(click.style(f"[{current_time}] 新: {len(all_data)} {trade_txt} 下次刷新: {wait_time}秒后... (按 Ctrl+C 退出)", fg='cyan'))
                            click.echo(click.style("=" * 80, fg='cyan'))

                    if not all_data:
                        fg = 'yellow' if is_trading_time() else 'blue'
                        current_time = datetime.now(ZoneInfo("Asia/Shanghai")).strftime('%H:%M:%S')
                        click.echo(click.style(f"[{current_time}]  {trade_txt} .下次刷新: {wait_time}秒后... (按 Ctrl+C 退出)", fg=fg))

                    time.sleep(wait_time)

                except KeyboardInterrupt:
                    click.echo("\n\n" + click.style("主力监控系统已停止", fg='red', bold=True))
                    break

    except Exception as e:
        click.echo(click.style(f"错误: {str(e)}", fg='red', bold=True), err=True)
        raise


@cli.command(name='mm')
@click.option('--search', default='', help='搜索关键词（匹配代码、名称或异动描述）')
@click.option('--interval', default=3, help='查询间隔（秒），默认3秒')
@click.option('--count', default=1000, help='每个市场获取的监控记录数，默认1000条')
@click.option('--split/--no-split', default=False, help='是否使用分隔符显示')
def market_monitor(interval, count, split, search):
    """实时监控市场异动数据（每3秒刷新）"""
    run_market_monitor(interval=interval, count=count, split=split, search=search)


# ==================== A股行情 ====================

@cli.command()
@click.argument('market')
@click.argument('code')
@click.option('--period', default='DAILY', help='周期 (DAILY/WEEKLY/MONTHLY/MIN_5/MIN_15/MIN_30/MIN_60/MINS)')
@click.option('--count', default=10, type=int, help='数量')
@click.option('--adjust', default='NONE', help='复权 (NONE/QFQ/HFQ)')
@click.option('--times', default=1, type=int, help='多周期倍数（MINS/DAYS 时生效）')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def kline(market, code, period, count, adjust, times, json_fmt):
    """A股K线数据

    opentdx kline SZ 000001 --period DAILY --count 10
    opentdx kline SH 600519 --period MIN_30 --count 50
    opentdx kline SZ 000001 --adjust QFQ
    """
    with TdxClient() as c:
        result = c.stock_kline(_parse_market(market), code, _parse_period(period),
                               count=count, adjust=_parse_adjust(adjust), times=times)
        _output(result, json_fmt)


@cli.command()
@click.argument('market')
@click.option('--count', default=10, type=int, help='数量')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def unusual(market, count, json_fmt):
    """异动数据

    opentdx unusual SZ --count 20
    """
    with TdxClient() as c:
        result = c.stock_unusual(_parse_market(market), count=count)
        _output(result, json_fmt)


@cli.command()
@click.argument('market')
@click.argument('code')
@click.option('--date', default=None, help='日期 YYYY-MM-DD（默认实时）')
@click.option('--count', default=20, type=int, help='数量')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def transaction(market, code, date, count, json_fmt):
    """逐笔成交

    opentdx transaction SZ 000001 --count 50
    opentdx transaction SZ 000001 --date 2026-03-03
    """
    d = _parse_date_option(date)
    with TdxClient() as c:
        # 直接让接口返回最近 count 条；不要先拿默认 1800 条再 [:count]，
        # 否则 (排序修复后) 取到的是当天最早的一段而不是最新的一段。
        result = c.stock_transaction(_parse_market(market), code, query_date=d, count=count)
        _output(result, json_fmt)


@cli.command()
@click.argument('market')
@click.argument('code')
@click.option('--date', default=None, help='日期 YYYY-MM-DD（默认实时）')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def tick(market, code, date, json_fmt):
    """分时图

    opentdx tick SZ 000001
    opentdx tick SH 999999 --date 2026-03-16
    """
    d = _parse_date_option(date)
    with TdxClient() as c:
        result = c.stock_tick_chart(_parse_market(market), code, query_date=d)
        _output(result, json_fmt)


@cli.command()
@click.argument('market')
@click.argument('code')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def auction(market, code, json_fmt):
    """竞价数据

    opentdx auction SZ 000001
    """
    with TdxClient() as c:
        result = c.stock_auction(_parse_market(market), code)
        _output(result, json_fmt)


# ==================== 扩展市场 ====================

@cli.command(name='g-kline')
@click.argument('market')
@click.argument('code')
@click.option('--period', default='DAILY', help='周期')
@click.option('--count', default=10, type=int, help='数量')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def g_kline(market, code, period, count, json_fmt):
    """扩展市场K线（港股/美股/期货）

    opentdx g-kline US_STOCK TSLA --period DAILY --count 10
    opentdx g-kline HK_MAIN_BOARD 00700
    """
    with TdxClient() as c:
        result = c.goods_kline(_parse_market(market), code, _parse_period(period), count=count)
        _output(result, json_fmt)


@cli.command(name='g-quote')
@click.argument('codes')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def g_quote(codes, json_fmt):
    """扩展市场报价

    opentdx g-quote "US_STOCK TSLA, HK_MAIN_BOARD 00700"
    """
    with TdxClient() as c:
        result = c.goods_quotes(_parse_codes(codes))
        _output(result, json_fmt)


@cli.command(name='goods-list')
@click.argument('market', type=int)
@click.option('--count', default=20, type=int, help='数量')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def goods_list(market, count, json_fmt):
    """扩展市场商品列表（期货合约等）

    opentdx goods-list 1 --count 10       (上期所)
    opentdx goods-list 30 --count 5       (橡胶)
    """
    with TdxClient() as c:
        result = c.goods_varieties(market, count=count)
        _output(result, json_fmt)


# ==================== MAC 协议 ====================

@cli.command()
@click.argument('board_type', default='HY')
@click.option('--count', default=20, type=int, help='数量')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def board(board_type, count, json_fmt):
    """板块列表

    opentdx board HY --count 10
    opentdx board DQ         (地区板块)
    opentdx board GN         (概念板块)
    opentdx board HK_ALL     (港股板块, 需扩展行情)
    opentdx board US_ALL     (美股板块, 需扩展行情)

    类型: HY/HY2/GN/FG/DQ/OTHER/YJ_LEVEL1/YJ_LEVEL2/YJ_LEVEL3/ALL
          HK_ALL/HK_GN/HK_HY/US_ALL/US_GN/US_HY
    """
    try:
        bt = getattr(BOARD_TYPE, board_type.upper())
        client = MacStandardClient()
    except AttributeError:
        try:
            bt = getattr(EX_BOARD_TYPE, board_type.upper())
            client = MacExtendedClient()
        except AttributeError:
            raise click.BadParameter(f"无效板块类型: {board_type}")

    if client.connect() is None:
        raise click.ClickException("连接服务器失败")
    try:
        result = client.get_board_list(bt, count=count)
        _output(result, json_fmt)
    finally:
        client.disconnect()


@cli.command(name='board-members')
@click.argument('symbol', default='881001')
@click.option('--count', default=20, type=int, help='数量')
@click.option('--sort', default='CHANGE_PCT', help='排序字段 (CODE/PRICE/VOLUME/AMOUNT/CHANGE_PCT/TURNOVER_RATE/ACTIVITY)')
@click.option('--order', default='DESC', help='排序方向 (ASC/DESC/NONE)')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def board_members(symbol, count, sort, order, json_fmt):
    """板块成分股行情

    opentdx board-members 880761 --count 10
    opentdx board-members 881394 --sort VOLUME --count 20
    opentdx board-members HK0281            (港股板块)
    opentdx board-members US0495            (美股板块)
    """
    from opentdx.const import SORT_TYPE, SORT_ORDER

    try:
        st = getattr(SORT_TYPE, sort.upper())
    except AttributeError:
        raise click.BadParameter(f"无效排序字段: {sort}")
    try:
        so = getattr(SORT_ORDER, order.upper())
    except AttributeError:
        raise click.BadParameter(f"无效排序方向: {order}")

    # 根据板块代码自动选择客户端
    if symbol.upper().startswith('HK') or symbol.upper().startswith('US'):
        client = MacExtendedClient()
    else:
        client = MacStandardClient()

    if client.connect() is None:
        raise click.ClickException("连接服务器失败")
    try:
        result = client.get_board_members_quotes(symbol, count=count, sort_type=st, sort_order=so)
        _output(result, json_fmt)
    finally:
        client.disconnect()


@cli.command(name='s-bars')
@click.argument('market')
@click.argument('code')
@click.option('--period', default='DAILY', help='周期')
@click.option('--count', default=10, type=int, help='数量')
@click.option('--adjust', default='NONE', help='复权 (NONE/QFQ/HFQ)')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def s_bars(market, code, period, count, adjust, json_fmt):
    """统一K线（A股/港股/美股通用）

    opentdx s-bars SZ 000001 --period DAILY --count 10
    opentdx s-bars HK_MAIN_BOARD 00700 --period DAILY
    opentdx s-bars US_STOCK TSLA --period WEEKLY --count 20
    """
    mkt = _parse_market(market)
    client = MacExtendedClient() if isinstance(mkt, EX_MARKET) else MacStandardClient()
    if client.connect() is None:
        raise click.ClickException("连接服务器失败")
    try:
        result = client.get_symbol_bars(mkt, code, _parse_period(period),
                                        count=count, fq=_parse_adjust(adjust))
        _output(result, json_fmt)
    finally:
        client.disconnect()


@cli.command(name='s-quotes')
@click.argument('codes')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def s_quotes(codes, json_fmt):
    """统一报价（A股/港股/美股通用，可自定义字段）

    opentdx s-quotes "SZ 000001, SH 600000"
    opentdx s-quotes "US_STOCK TSLA, HK_MAIN_BOARD 00700"
    """
    pairs = _parse_codes(codes)
    # 根据第一个 code 的市场类型选择客户端
    mkt = pairs[0][0]
    client = MacExtendedClient() if isinstance(mkt, EX_MARKET) else MacStandardClient()
    if client.connect() is None:
        raise click.ClickException("连接服务器失败")
    try:
        result = client.get_symbol_quotes(pairs)
        _output(result['stocks'] if isinstance(result, dict) else result, json_fmt)
    finally:
        client.disconnect()


@cli.command()
@click.argument('market')
@click.option('--count', default=10, type=int, help='数量')
@click.option('--json', 'json_fmt', is_flag=True, default=False, help='JSON 输出')
def monitor(market, count, json_fmt):
    """主力监控

    opentdx monitor SH --count 10
    opentdx monitor SZ --count 20
    """
    client = MacStandardClient()
    if client.connect() is None:
        raise click.ClickException("连接服务器失败")
    try:
        result = client.get_market_monitor(_parse_market(market), count=count)
        _output(result, json_fmt)
    finally:
        client.disconnect()


@cli.command()
@click.option('--host', default=None, help='监听地址（默认 127.0.0.1）')
@click.option('--port', default=None, type=int, help='监听端口（默认 8709）')
@click.option('--data-dir', default=None, help='数仓目录（默认 db/data）')
@click.option('--pool-size', default=4, type=int, help='socket 连接池大小（默认 4）')
@click.option('--memo-ttl', default=1800, type=int, help='结果缓存 TTL 秒数（默认 1800）')
@click.option('--workers', default=1, type=int, help='进程数（>1 时各自独立缓存与连接池）')
@click.option('--log-level', default='info', help='日志级别')
def serve(host, port, data_dir, pool_size, memo_ttl, workers, log_level):
    """启动 HTTP 网关（Parquet/DuckDB 缓存 + socket 回源）

    \b
    opentdx serve                        # 127.0.0.1:8709，数仓默认 db/data
    opentdx serve --port 9000 --pool-size 8
    opentdx serve --workers 4            # 多进程横向扩展

    接口：
      GET /kline|tick|trade|quotes|board|members|unusual|symbol|flow|belong|auction
      GET /{kind}/stream         SSE 流式
      GET /{kind}/stream.ndjson  NDJSON 流式
      GET /sql?q=SELECT...       数仓只读查询
      GET /tables /stats /health
    """
    import os

    # tdx_gateway 是项目根下的正式子包（与 opentdx 平级），
    # 源码运行时需要仓库根在 sys.path 上；pip 安装后则直接可导入。
    _repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    import sys as _sys
    if os.path.isdir(os.path.join(_repo, 'tdx_gateway')) and _repo not in _sys.path:
        _sys.path.insert(0, _repo)
    try:
        import uvicorn
        import tdx_gateway  # noqa: F401
    except ImportError as e:
        raise click.ClickException(
            f"网关依赖缺失（{e}）；请安装：pip install \"opentdx[server]\""
        ) from None

    if data_dir:
        os.environ['TDX_GATEWAY_DATA_DIR'] = data_dir
    os.environ['TDX_GATEWAY_POOL_SIZE'] = str(pool_size)
    os.environ['TDX_GATEWAY_MEMO_TTL'] = str(memo_ttl)

    if workers > 1:
        uvicorn.run('tdx_gateway.app:create_app', factory=True,
                    host=host or '127.0.0.1', port=port or 8709,
                    log_level=log_level, workers=workers)
    else:
        from tdx_gateway.app import create_app
        uvicorn.run(create_app(), host=host or '127.0.0.1', port=port or 8709,
                    log_level=log_level)


if __name__ == '__main__':
    cli()
