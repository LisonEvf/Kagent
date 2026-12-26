"""
TdxClient — 通达信行情统一入口。

内部持有 MacStandardClient（A股，7709）和 MacExtendedClient（扩展市场，7727）
两个纯 MAC 协议客户端，一个实例覆盖所有市场，自动管理连接/登录/断开。

用法::

    with TdxClient() as client:
        kline = client.stock_kline(MARKET.SZ, '000001', PERIOD.DAILY, count=10)

单位约定：价格—元；成交量—股；成交额—元；换手率—%；时间—datetime/time 对象。
"""

from __future__ import annotations

import threading
from datetime import date

from opentdx.client import MacStandardClient, MacExtendedClient
from opentdx.client.transport import _normalize_code_list
from opentdx.const import (
    ADJUST, BOARD_TYPE, CATEGORY, EX_BOARD_TYPE, EX_CATEGORY, EX_MARKET,
    FILTER_TYPE, MARKET, PERIOD, SORT_ORDER, SORT_TYPE,
)
from opentdx.utils.bitmap import Fields


# ── 进程级连接共享 ──
# 同一进程内多次 `with TdxClient()` 复用同一对 TCP 连接（选服/建连/登录只做一次），
# 引用计数归零时才真正断开。线程安全。
_shared_clients: dict[str, object] = {}
_shared_refs = 0
_shared_lock = threading.Lock()


def _acquire_shared(kind: str):
    """获取共享客户端（不存在则创建），不负责连接。"""
    global _shared_refs
    with _shared_lock:
        _shared_refs += 1
        client = _shared_clients.get(kind)
        if client is None:
            client = (MacStandardClient(True, True) if kind == 'q'
                      else MacExtendedClient(True, True))
            _shared_clients[kind] = client
        return client


def _release_shared():
    """引用计数减一，归零时断开全部共享连接。"""
    global _shared_refs
    with _shared_lock:
        _shared_refs -= 1
        if _shared_refs > 0:
            return
        _shared_refs = 0  # 防止异常路径把计数减成负数
        clients = dict(_shared_clients)
        _shared_clients.clear()
    for client in clients.values():
        if getattr(client, 'connected', False):
            client.disconnect()


class TdxClient:
    """通达信行情统一路由（内部持有 MacStandardClient + MacExtendedClient）。"""

    def __init__(self, share_connection: bool = True, raise_exception: bool = False,
                 endpoint: tuple[str, int] | None = None, structured_docs: bool = False):
        self._quotation_client = None
        self._ex_quotation_client = None
        self._share_connection = share_connection
        # endpoint 指向本机 opentdxd 的 TDX Socket 兼容口；两条逻辑客户端
        # （A 股 / 扩展市场）都连同一个端口，由守护进程按 msg_id 路由上游。
        self._endpoint = (str(endpoint[0]), int(endpoint[1])) if endpoint else None
        if self._endpoint and share_connection:
            raise ValueError("endpoint 仅支持 share_connection=False")
        # raise_exception=True：网络/解析失败时抛异常给调用方判断，
        # 而不是静默返回 None/[]（那会让「断网」伪装成「停牌/无数据」）。
        self._raise_exception = bool(raise_exception)
        self._structured_docs = bool(structured_docs)
        self._acquired: list[str] = []  # 本实例从共享池拿到的 client，退出时逐个归还

    # ---- 上下文管理器 ----
    # with 块复用进程级共享连接：选服/建连/登录只做一次，引用计数归零才断开。

    def _ensure_connected(self, client, name: str):
        if client.connected:
            return client
        if client.connect() is None:
            raise RuntimeError(f"{name} 连接行情服务器失败（所有 host 均不可用）")
        return client

    def __enter__(self):
        if self._share_connection:
            if self._quotation_client is None:
                self._quotation_client = _acquire_shared('q')
                if self._structured_docs:
                    self._quotation_client._structured_docs = True
                self._acquired.append('q')
            if self._ex_quotation_client is None:
                self._ex_quotation_client = _acquire_shared('eq')
                if self._structured_docs:
                    self._ex_quotation_client._structured_docs = True
                self._acquired.append('eq')
        else:
            self._quotation_client = self._quotation_client or MacStandardClient(
                True, True, False, self._raise_exception, endpoint=self._endpoint,
                structured_docs=self._structured_docs)
            self._ex_quotation_client = self._ex_quotation_client or MacExtendedClient(
                True, True, False, self._raise_exception, endpoint=self._endpoint,
                structured_docs=self._structured_docs)

        try:
            self._ensure_connected(self._quotation_client, 'A股客户端')
            self._ensure_connected(self._ex_quotation_client, '扩展市场客户端')
        except Exception:
            # __enter__ 抛异常时 Python 不会调用 __exit__，这里自行归还引用
            for _ in self._acquired:
                _release_shared()
            self._acquired.clear()
            self._quotation_client = None
            self._ex_quotation_client = None
            raise
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._share_connection:
            # 每个 client 各占一个引用，必须逐个归还（此前只归还一次，连接永不释放）
            for _ in self._acquired:
                _release_shared()
            self._acquired.clear()
            # 归还后不再持有共享池里的 client，允许同一实例再次 with
            self._quotation_client = None
            self._ex_quotation_client = None
        else:
            if self._quotation_client and self._quotation_client.connected:
                self._quotation_client.disconnect()
            if self._ex_quotation_client and self._ex_quotation_client.connected:
                self._ex_quotation_client.disconnect()

    # ---- 内部 ----

    def q_client(self):
        """获取 A股 客户端（首次访问时创建并连接，断开时自动重连）。"""
        if self._quotation_client is None:
            self._quotation_client = (_acquire_shared('q') if self._share_connection
                                      else MacStandardClient(True, True, False,
                                                             self._raise_exception,
                                                             endpoint=self._endpoint,
                                                             structured_docs=self._structured_docs))
            if self._share_connection:
                if self._structured_docs:
                    self._quotation_client._structured_docs = True
                self._acquired.append('q')
        # 首次创建后也必须连接：此前这里只在"已存在但断开"时重连，
        # 导致新实例的第一次数据调用静默返回 []/None。
        return self._ensure_connected(self._quotation_client, 'A股客户端')

    def eq_client(self):
        """获取 扩展市场 客户端（首次访问时创建并连接，断开时自动重连）。"""
        if self._ex_quotation_client is None:
            self._ex_quotation_client = (_acquire_shared('eq') if self._share_connection
                                         else MacExtendedClient(True, True, False,
                                                                self._raise_exception,
                                                                endpoint=self._endpoint,
                                                                structured_docs=self._structured_docs))
            if self._share_connection:
                if self._structured_docs:
                    self._ex_quotation_client._structured_docs = True
                self._acquired.append('eq')
        return self._ensure_connected(self._ex_quotation_client, '扩展市场客户端')

    def _market_client(self, market):
        """按市场类型选 7709 / 7727：EX_MARKET 走扩展行情主站。"""
        return self.eq_client() if isinstance(market, EX_MARKET) else self.q_client()

    def _board_client(self, board_symbol):
        if isinstance(board_symbol, EX_CATEGORY):
            return self.eq_client()
        if isinstance(board_symbol, str) and board_symbol.upper().startswith(("HK", "US")):
            return self.eq_client()
        return self.q_client()

    # ================================================================
    #  A股 — K线 / 分时 / 成交 / 竞价 / 异动
    # ================================================================

    def stock_kline(
        self,
        market: MARKET,
        code: str,
        period: PERIOD,
        start: int = 0,
        count: int = 800,
        times: int = 1,
        adjust: ADJUST = ADJUST.NONE,
    ) -> list[dict]:
        """A 股 K 线。period 见 PERIOD；times 用于 MINS/DAYS/SECONDS 多周期；adjust 支持 NONE/QFQ/HFQ。

        返回按日期**升序**（旧→新）；start 为从最新往旧的偏移（start=0 最新，分页递增可拉全量历史）。"""
        return self._market_client(market).get_symbol_bars(market, code, period, times, start, count, adjust)

    def stock_tick_chart(self, market: MARKET, code: str, query_date: date = None, start: int = 0, count: int = 0xBA00, **kwargs) -> list[dict]:
        """分时图。query_date 为 None 取实时，否则查询历史（旧参数名 date 兼容）。"""
        if 'date' in kwargs:
            query_date = kwargs.pop('date')
        result = self._market_client(market).get_symbol_tick_chart(market, code, query_date)
        return result['charts'] if result else []

    def stock_transaction(self, market: MARKET, code: str, query_date: date = None, count: int = None, **kwargs) -> list[dict]:
        """逐笔成交。query_date 为 None 取实时，否则查询历史；count 控制条数（默认 1800/2000）。"""
        if 'date' in kwargs:
            query_date = kwargs.pop('date')
        n = count if count else (2000 if query_date else 1800)
        return self._market_client(market).get_symbol_transactions(market, code, count=n, query_date=query_date)

    def stock_auction(self, market: MARKET, code: str) -> dict:
        """集合竞价数据（9:15–9:25），返回 {market, code, items:[...]}。"""
        return self._market_client(market).get_auction(market, code)

    def stock_unusual(self, market: MARKET, start: int = 0, count: int = 0) -> list[dict]:
        """异动数据（主力监控精灵），count=0 为全部（仅 A 股）。"""
        if isinstance(market, EX_MARKET):
            raise TypeError("stock_unusual 仅支持 A 股 MARKET")
        return self.q_client().get_market_monitor(market, start, count)

    # ================================================================
    #  A股 — 板块 / 资金流向 / 主力监控
    # ================================================================

    def stock_board_list(self, market: BOARD_TYPE | EX_BOARD_TYPE = BOARD_TYPE.ALL, count: int = 10000) -> list[dict]:
        """板块列表（行业/地区/概念/港股/美股等）。EX_BOARD_TYPE 自动走 7727。"""
        client = self.eq_client() if isinstance(market, EX_BOARD_TYPE) else self.q_client()
        return client.get_board_list(market, count)

    def stock_board_members(
        self,
        board_symbol: str | CATEGORY | EX_CATEGORY = "881001",
        count: int = 100000,
        sort_type: SORT_TYPE = SORT_TYPE.CHANGE_PCT,
        sort_order: SORT_ORDER = SORT_ORDER.DESC,
        fields: Fields | None = None,
    ) -> list[dict]:
        """板块成分报价，支持排序和自定义字段。HK/US 板块自动走 7727。"""
        client = self._board_client(board_symbol)
        return client.get_board_members_quotes(board_symbol, count, sort_type, sort_order, fields)

    def stock_board_top_members(self, board_symbol: str | CATEGORY | EX_CATEGORY = "881001", count: int = 20) -> list[dict]:
        """板块活跃度最高的成分股。HK/US 板块自动走 7727。"""
        return self._board_client(board_symbol).top_board_members(board_symbol, count)

    def stock_belong_board(self, market: MARKET, code: str) -> list[dict] | None:
        """查询个股所属板块，返回板块列表（board_type/market/board_symbol/name/close 等）。"""
        result = self.q_client().get_symbol_belong_board(code, market)
        return result['data'] if result else None

    def stock_capital_flow(self, market: MARKET, code: str) -> dict | None:
        """个股资金流向（当日 + 5 日主力/散户净流入等 13 项字段）。"""
        result = self.q_client().get_symbol_zjlx(code, market)
        return result['data'] if result else None

    def stock_quotes_fields(
        self,
        code_list: list[tuple[MARKET, str]],
        fields: Fields | None = None,
    ) -> list[dict]:
        """行情报价（支持 FieldBit/PresetField 自定义字段）。

        A 股走 7709、扩展市场走 7727；A 股 + 扩展市场混合列表请分开调用。
        """
        pairs = _normalize_code_list(code_list)
        if not pairs:
            return []
        markets = {isinstance(m, EX_MARKET) for m, _ in pairs}
        if len(markets) > 1:
            raise ValueError("stock_quotes_fields 不支持 A 股与扩展市场混合批量，请分开调用")
        client = self.eq_client() if markets == {True} else self.q_client()
        result = client.get_symbol_quotes(pairs, fields)
        return result['stocks'] if result else []

    def stock_market_monitor(self, market: MARKET, start: int = 0, count: int = 10) -> list[dict]:
        """主力监控数据（仅 A 股）。"""
        if isinstance(market, EX_MARKET):
            raise TypeError("stock_market_monitor 仅支持 A 股 MARKET")
        return self.q_client().get_market_monitor(market, start, count)

    # ================================================================
    #  A股 — 多日分时 / 代码表 / 个股特征 / 服务器信息
    # ================================================================

    def stock_tick_charts(
        self, market: MARKET, code: str, query_date: date = None, days: int = 5,
    ) -> dict:
        """多日分时图（一次获取多天），query_date 为 None 取今天。"""
        return self._market_client(market).get_multi_tick_charts(market, code, query_date, days)

    def stock_kline_offset(self, offset: int = 0, count: int = 128000) -> dict | None:
        """证券代码表查询（0x124A；仅 offset=0 返回代码表首页）。"""
        return self.q_client().get_kline_offset(offset, count)

    def stock_symbol_info(self, market: MARKET, code: str) -> dict:
        """个股简要特征（现价/涨跌/内外盘/换手/均价等）。"""
        return self._market_client(market).get_symbol_info(market, code)

    def server_info(self) -> dict | None:
        """服务器交易日时段和状态参数。"""
        return self.q_client().get_server_info()

    def download_file(self, filename: str, filesize: int = 0, report_hook=None) -> bytearray:
        """MAC 协议下载服务器文件（如板块文件）。"""
        return self.q_client().download_mac_file(filename, filesize, report_hook)

    # ================================================================
    #  扩展市场 — 品种 / 报价 / K线 / 分时 / 成交（7727）
    # ================================================================

    def goods_varieties(self, market: int, start: int = 0, count: int = 600) -> list[dict]:
        """扩展市场品种列表。market 为商品市场号 int（如 1=上期所），非 EX_MARKET 枚举值。"""
        return self.eq_client().get_goods_list(market, start, count)

    def goods_quotes(self, code_list: EX_MARKET | list[tuple[EX_MARKET, str]], code: str = None) -> list[dict]:
        """商品报价（期货/港股/美股），支持单只或批量，返回 market/code/name + COMMON 字段。"""
        result = self.eq_client().get_symbol_quotes(_normalize_code_list(code_list, code))
        return result['stocks'] if result else []

    def goods_kline(self, market: EX_MARKET, code: str, period: PERIOD, start: int = 0, count: int = 800, times: int = 1) -> list[dict]:
        """商品 K 线（期货 / 港股 / 美股）。"""
        return self.eq_client().get_symbol_bars(market, code, period, times, start, count)

    def goods_tick_chart(self, market: EX_MARKET, code: str, query_date: date = None, **kwargs) -> list[dict]:
        """商品分时图，query_date 为 None 取实时（旧参数名 date 兼容）。"""
        if 'date' in kwargs:
            query_date = kwargs.pop('date')
        result = self.eq_client().get_symbol_tick_chart(market, code, query_date)
        return result['charts'] if result else []

    def goods_history_transaction(self, market: EX_MARKET, code: str, query_date: date, **kwargs) -> list[dict]:
        """商品历史成交（旧参数名 date 兼容）。"""
        if 'date' in kwargs:
            query_date = kwargs.pop('date')
        return self.eq_client().get_symbol_transactions(market, code, count=2000, query_date=query_date)


if __name__ == '__main__':
    import pandas as pd

    with TdxClient() as client:
        print('--- server_info ---')
        print(client.server_info())

        print('--- stock_kline ---')
        print(pd.DataFrame(client.stock_kline(MARKET.SH, '999999', PERIOD.DAILY, count=5)))

        print('--- stock_tick_chart ---')
        print(pd.DataFrame(client.stock_tick_chart(MARKET.SZ, '000001')))

        print('--- stock_transaction ---')
        print(pd.DataFrame(client.stock_transaction(MARKET.SZ, '000001')))

        print('--- stock_auction ---')
        print(pd.DataFrame(client.stock_auction(MARKET.SZ, '000001')['items']))

        print('--- stock_symbol_info ---')
        print(client.stock_symbol_info(MARKET.SZ, '000001'))

        print('--- stock_board_list ---')
        print(client.stock_board_list(BOARD_TYPE.ALL, count=5))

        print('--- stock_board_members ---')
        print(pd.DataFrame(client.stock_board_members(board_symbol="881001", count=5)))

        print('--- goods_quotes ---')
        print(pd.DataFrame(client.goods_quotes(EX_MARKET.US_STOCK, 'TSLA')))

        print('--- goods_kline ---')
        print(pd.DataFrame(client.goods_kline(EX_MARKET.US_STOCK, 'TSLA', PERIOD.DAILY, count=5)))

        print('--- goods_tick_chart ---')
        print(pd.DataFrame(client.goods_tick_chart(EX_MARKET.US_STOCK, 'TSLA')))
