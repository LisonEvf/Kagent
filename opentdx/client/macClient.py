from __future__ import annotations

import math
from datetime import date

from .baseClient import BaseClient
from .transport import update_last_ack_time, _paginate, _normalize_code_list
from opentdx.const import (
    ADJUST, BOARD_TYPE, CATEGORY, EX_BOARD_TYPE, EX_CATEGORY,
    EX_MARKET, FILTER_TYPE, MARKET, PERIOD, SORT_ORDER, SORT_TYPE,
    mac_ex_hosts, mac_hosts,
)
from opentdx.parser.mac_quotation import (
    Auction, BoardList, BoardMembersQuotes, FileDownload, FileList,
    GoodsList, HeartBeat, KlineOffset, ServerInfo, SymbolBar, SymbolBelongBoard,
    SymbolCapitalFlow, SymbolInfo, SymbolQuotes, SymbolTickChart,
    SymbolTransaction, TickCharts, Unusual,
)
from opentdx.utils.bitmap import Fields, PresetField
from opentdx.utils.log import log


# 0x122B（统一报价）服务端单次最多返回 80 只；超过必须由客户端分片。
MAX_QUOTE_COUNT = 80

# 港股 K 线行情的成交量单位是「手」，而 A 股/美股是「股」；报价/分时是「股」。
# 这里把 K 线统一换算成股（×100），否则 turnover 会 100 倍偏低。
_HK_LOT_MARKETS = frozenset({
    EX_MARKET.HK_INDEX,
    EX_MARKET.HK_MAIN_BOARD,
    EX_MARKET.HK_GEM,
    EX_MARKET.HK_FUND,
    EX_MARKET.HK_STOCK_GGT,
    EX_MARKET.HK_DARK_POOL,
})


class MacClient(BaseClient):
    """MAC 协议行情客户端 — 连接指定行情主站，覆盖 A 股 / 板块 / 扩展市场统一行情。"""

    hosts = mac_hosts
    port = 7709
    is_extended = False  # MacExtendedClient 覆盖为 True

    def __init__(self, multithread=False, heartbeat=False, auto_retry=False,
                 raise_exception=False, endpoint=None, structured_docs=False):
        hosts = self.hosts
        port = self.port
        if endpoint:
            ip, local_port = endpoint
            hosts = [("opentdxd", str(ip), int(local_port))]
            port = int(local_port)
        super().__init__(hosts, port, multithread, heartbeat, auto_retry, raise_exception)
        self._structured_docs = bool(structured_docs)

    # ── 连接 ──

    def connect(self, ip=None, time_out=5, bind_port=None, bind_ip='0.0.0.0'):
        """建连后立即做 session init（0x120F）。

        0x2562（扩展市场品种列表）等报文依赖该初始化，只 connect 不 login
        会让服务端一直等到超时并断开连接。
        """
        result = super().connect(ip, time_out, bind_port, bind_ip)
        if result is None:
            return None
        self.login()
        return self

    def _do_heartbeat(self):
        """MAC 协议心跳（msg_id 0x1200）"""
        return self.call(HeartBeat())

    # ── 客户端 / 报文类型匹配校验 ──

    def _check_board_type(self, board_type) -> bool:
        """EX_BOARD_TYPE 只能走 7727，BOARD_TYPE 只能走 7709。

        两者数值重叠（HK_ALL=0=HY、US_ALL=3=GN…），走错端口会"成功"返回
        另一套板块数据，比报错更危险。
        """
        if isinstance(board_type, EX_BOARD_TYPE) and not self.is_extended:
            log.warning("EX_BOARD_TYPE=%s 需要 MacExtendedClient(7727)，当前连接 7709", board_type)
            return False
        if isinstance(board_type, BOARD_TYPE) and self.is_extended:
            log.warning("BOARD_TYPE=%s 只能用于 7709，当前连接 7727", board_type)
            return False
        return True

    def _check_board_symbol(self, board_symbol) -> bool:
        if isinstance(board_symbol, str):
            if board_symbol.upper().startswith(("HK", "US")) and not self.is_extended:
                log.warning("板块 %s 需要 MacExtendedClient(7727)，当前连接 7709", board_symbol)
                return False
        elif isinstance(board_symbol, EX_CATEGORY) and not self.is_extended:
            log.warning("EX_CATEGORY.%s 需要 MacExtendedClient(7727)", board_symbol.name)
            return False
        elif isinstance(board_symbol, CATEGORY) and self.is_extended:
            log.warning("CATEGORY.%s 只能用于 7709", board_symbol.name)
            return False
        return True

    def login(self, show_info=False) -> bool:
        """登录验证 — MAC 协议无独立 Login 报文，使用 ServerInfo 探测连接有效性"""
        try:
            info = self.call(ServerInfo())
            if show_info:
                log.info("server info: %s", info)
            return info is not None
        except Exception as e:
            log.error("login failed: %s", e)
            return False

    # ── 板块 ──

    @update_last_ack_time
    def get_board_count(self, market: BOARD_TYPE | EX_BOARD_TYPE):
        if not self._check_board_type(market):
            return 0
        result = self.call(BoardList(market))
        return result['total'] if result else 0

    @update_last_ack_time
    def get_board_list(self, market: BOARD_TYPE | EX_BOARD_TYPE, count=10000):
        if not self._check_board_type(market):
            return None
        MAX_LIST_COUNT = 150
        log.debug("TDX 板块列表：%s 查询总量%s", market, count)

        if getattr(self, "_structured_docs", False):
            from . import structured_docs as _sd

            return _paginate(
                lambda start, page_size: _sd.get_board_list_page(
                    self, market=market, start=start, page_size=page_size
                ),
                MAX_LIST_COUNT, count,
            )

        def _fetch(start, page_size):
            return self.call(BoardList(board_type=market, start=start, page_size=page_size))

        return _paginate(_fetch, MAX_LIST_COUNT, count, result_key='items')

    @update_last_ack_time
    def get_board_members_quotes(
        self, board_symbol: str | CATEGORY | EX_CATEGORY = "881001", count=100000,
        sort_type: SORT_TYPE = SORT_TYPE.CHANGE_PCT,
        sort_order=SORT_ORDER.DESC,
        fields: Fields | None = None,
        exclude_flags: list[FILTER_TYPE] | None = None,
    ):
        if not self._check_board_symbol(board_symbol):
            return None
        MAX_LIST_COUNT = 80
        log.debug("TDX 板块成分报价：%s 查询总量%s", board_symbol, count)

        if getattr(self, "_structured_docs", False):
            from . import structured_docs as _sd

            return _paginate(
                lambda start, page_size: _sd.get_board_members_page(
                    self, board_symbol=board_symbol, start=start, page_size=page_size,
                    sort_type=sort_type, sort_order=sort_order,
                    fields=fields, exclude_flags=exclude_flags,
                ),
                MAX_LIST_COUNT, count,
            )

        def _fetch(start, page_size):
            result = self.call(BoardMembersQuotes(
                board_symbol=board_symbol, start=start, page_size=page_size,
                sort_type=sort_type, sort_order=sort_order,
                fields=fields if fields else PresetField.COMMON,
                exclude_flags=exclude_flags,
            ))
            if result:
                self._normalize_shares(result.get('stocks', []))  # 万股→股，与 get_symbol_quotes 一致
            return result

        return _paginate(_fetch, MAX_LIST_COUNT, count, result_key='stocks')

    @update_last_ack_time
    def top_board_members(self, board_symbol: str | CATEGORY | EX_CATEGORY = "881001", count=20,
                          exclude_flags: list[FILTER_TYPE] | None = None):
        return self.get_board_members_quotes(
            board_symbol=board_symbol,
            count=count,
            sort_type=SORT_TYPE.ACTIVITY,
            sort_order=SORT_ORDER.DESC,
            fields=PresetField.ENHANCED,
            exclude_flags=exclude_flags,
        )

    @update_last_ack_time
    def get_board_members(self, board_symbol: str | CATEGORY | EX_CATEGORY = "881001",
                          count=100000, sort_type: SORT_TYPE = SORT_TYPE.CODE,
                          sort_order=SORT_ORDER.NONE,
                          exclude_flags: list[FILTER_TYPE] | None = None):
        if not self._check_board_symbol(board_symbol):
            return None
        MAX_LIST_COUNT = 80
        log.debug("TDX 板块成员：%s 查询总量%s", board_symbol, count)

        def _fetch(start, page_size):
            return self.call(BoardMembersQuotes(
                board_symbol=board_symbol, start=start, page_size=page_size,
                sort_type=sort_type, sort_order=sort_order,
                fields=PresetField.NONE,
                exclude_flags=exclude_flags,
            ))

        return _paginate(_fetch, MAX_LIST_COUNT, count, result_key='stocks')

    @update_last_ack_time
    def count_board_members(self, board_symbol: str | CATEGORY | EX_CATEGORY = "881001",
                            count=1, sort_type: SORT_TYPE = SORT_TYPE.CODE,
                            sort_order=SORT_ORDER.NONE,
                            exclude_flags: list[FILTER_TYPE] | None = None):
        if not self._check_board_symbol(board_symbol):
            return None
        return self.call(BoardMembersQuotes(
            board_symbol=board_symbol, start=0, page_size=count,
            sort_type=sort_type, sort_order=sort_order, fields=PresetField.NONE,
            exclude_flags=exclude_flags,
        ))

    @update_last_ack_time
    def get_symbol_belong_board(self, symbol: str, market: MARKET) -> dict:
        if getattr(self, "_structured_docs", False):
            from . import structured_docs as _sd

            return _sd.get_belong_board_doc(self, market=market, code=symbol)
        return self.call(SymbolBelongBoard(symbol=symbol, market=market))

    @update_last_ack_time
    def get_symbol_zjlx(self, symbol: str, market: MARKET) -> dict:
        if not isinstance(market, MARKET):
            raise TypeError(f"market 参数必须为 MARKET 类型，当前类型: {type(market).__name__}")
        if getattr(self, "_structured_docs", False):
            from . import structured_docs as _sd

            return _sd.get_capital_flow_doc(self, market=market, code=symbol)
        return self.call(SymbolCapitalFlow(symbol=symbol, market=market))

    # ── 数据规范化（接口层统一） ──

    def _normalize_shares(self, stocks: list[dict]) -> None:
        """股本单位统一：服务端返回万股，接口层换算为股（parser 保持原值）。"""
        for s in stocks:
            for k in ('total_shares', 'float_shares'):
                if k in s and s[k]:
                    s[k] = s[k] * 10000

    # ── 统一行情：K线 / 分时 / 报价 / 成交 ──

    @update_last_ack_time
    def get_symbol_bars(
        self, market: MARKET | EX_MARKET, code: str, period: PERIOD,
        times: int = 1, start: int = 0, count: int = 800, fq: ADJUST = ADJUST.NONE,
    ):
        MAX_LIST_COUNT = 700
        log.debug("TDX bar :%s %s %s 查询总量%s %s", market, code, period, count, start)
        hk_lot = isinstance(market, EX_MARKET) and market in _HK_LOT_MARKETS

        if getattr(self, "_structured_docs", False):
            from . import structured_docs as _sd

            def _fetch_structured(start_pos, page_size):
                return _sd.get_kline_charts(
                    self, market=market, code=code, period=period, times=times,
                    start=start_pos, count=page_size, adjust=fq, hk_lot=hk_lot,
                )

            return _paginate(_fetch_structured, MAX_LIST_COUNT, count,
                             start=start, prepend=True)

        def _fetch(start_pos, page_size):
            parser = SymbolBar(market=market, code=code, period=period, times=times,
                               start=start_pos, count=page_size, fq=fq)
            result = self.call(parser)
            if not result:
                return []
            part = result.get('charts', [])
            for bar in part:
                # 港股 K 线行的成交量是「手」，A 股/美股是「股」；统一成股后再算换手，
                # 否则港股 turnover 会 100 倍偏低（00700 实测 0.0 vs 0.264）。
                if hk_lot and bar.get('vol'):
                    bar['vol'] = bar['vol'] * 100
                fs = (bar.get('float_shares') or 0) * 10000  # 万股→股
                bar['float_shares'] = fs
                # 指数/无流通股本品种 fs≈0（如 5e-31），需用阈值判断，避免除零产生垃圾值
                bar['turnover'] = round(bar['vol'] / fs * 100, 2) if fs > 1 and bar.get('vol') else 0
            return part

        # start=0 是最新一页，页序号越大越旧；prepend 保证最终仍按时间升序。
        return _paginate(_fetch, MAX_LIST_COUNT, count, start=start, prepend=True)

    @update_last_ack_time
    def get_symbol_tick_chart(
        self, market: MARKET | EX_MARKET, code: str, query_date: date = None,
    ):
        if getattr(self, "_structured_docs", False):
            from . import structured_docs as _sd

            return {"charts": _sd.get_tick_charts(
                self, market=market, code=code, query_date=query_date,
            )}
        result = self.call(SymbolTickChart(market=market, code=code, query_date=query_date))
        # 尾部 turnover 已经是百分比（与 0x122B 报价一致），不能再除 10000
        return result

    @update_last_ack_time
    def get_symbol_quotes(
        self,
        code_list: list[tuple[MARKET | EX_MARKET, str]],
        fields: Fields | None = None,
    ):
        pairs = _normalize_code_list(code_list)
        if not pairs:
            # 旧文档写"空列表=全市场"，实际服务端直接报错/返回空；返回空结构避免 None 崩溃
            return {'count': 0, 'total': 0, 'stocks': []}

        if getattr(self, "_structured_docs", False):
            from . import structured_docs as _sd

            stocks = []
            for i in range(0, len(pairs), MAX_QUOTE_COUNT):
                stocks.extend(_sd.get_quotes_page(
                    self, pairs=pairs[i:i + MAX_QUOTE_COUNT], fields=fields,
                ))
            return {'count': len(stocks), 'total': len(stocks), 'stocks': stocks}

        stocks: list[dict] = []
        # 0x122B 服务端单次最多 80 只，超过必须分片；否则静默丢失后面的标的
        for i in range(0, len(pairs), MAX_QUOTE_COUNT):
            chunk = pairs[i:i + MAX_QUOTE_COUNT]
            result = self.call(SymbolQuotes(
                code_list=chunk,
                fields=fields if fields else PresetField.COMMON,
            ))
            if not result:
                continue
            stocks.extend(result.get('stocks', []))

        self._normalize_shares(stocks)  # 万股→股
        return {'count': len(stocks), 'total': len(stocks), 'stocks': stocks}

    @update_last_ack_time
    def get_symbol_transactions(
        self, market: MARKET | EX_MARKET, code: str, count: int = 100000,
        start: int = 0, query_date: date = None,
    ) -> list:
        MAX_TRANSACTION_COUNT = 1000
        log.debug("TDX 逐笔成交：%s.%s 查询总量%s", market.name, code, count)

        def _fetch(current_start, page_size):
            parser = SymbolTransaction(
                market=market, code=code, count=page_size,
                start=current_start, query_date=query_date,
            )
            result = self.call(parser)
            if not result:
                return []
            return result.get('transactions', [])

        # 同 K 线：start=0 是最新一页，页内升序；prepend 保证全局时间升序
        return _paginate(_fetch, MAX_TRANSACTION_COUNT, count, start=start, prepend=True)

    @update_last_ack_time
    def get_market_monitor(self, market: MARKET, start: int = 0, count: int = 10) -> list[dict]:
        return _paginate(
            lambda s, c: self.call(Unusual(market, s, c)),
            600, count, start,
        )

    @update_last_ack_time
    def get_auction(self, market: MARKET, code: str, start: int = 0, count: int = 500) -> dict:
        """MAC竞价数据 — 比旧版竞价协议字段更完整"""
        if getattr(self, "_structured_docs", False):
            from . import structured_docs as _sd

            return _sd.get_auction(self, market=market, code=code, start=start, count=count)
        return self.call(Auction(market, code, start, count))

    @update_last_ack_time
    def get_multi_tick_charts(
        self, market: MARKET, code: str, query_date: date = None, days: int = 5,
    ) -> dict:
        """多日分时图 — 一次获取多天的分时数据。query_date 缺省时取今天（服务器要求显式日期）。"""
        return self.call(TickCharts(market, code, query_date or date.today(), days))

    @update_last_ack_time
    def get_symbol_info(self, market: MARKET, code: str) -> dict:
        """获取个股简要特征（现价/涨跌/内外盘/换手等）"""
        if getattr(self, "_structured_docs", False):
            from . import structured_docs as _sd

            return _sd.get_symbol_info(self, market=market, code=code)
        return self.call(SymbolInfo(market, code))

    @update_last_ack_time
    def get_kline_offset(self, offset: int = 0, count: int = 128000) -> dict | None:
        """证券代码表查询(0x124A, 历史命名遗留; 实测返回代码表首页500条, 与K线无关)"""
        return self.call(KlineOffset(offset, count))

    @update_last_ack_time
    def get_server_info(self) -> dict | None:
        """获取服务器交易日时段、状态参数"""
        return self.call(ServerInfo())

    @update_last_ack_time
    def get_goods_list(
        self, market: int, start: int = 0, count: int = 600,
    ) -> list[dict]:
        """MAC扩展市场品种列表（期货/期权等合约信息），market 为商品市场号（如 1=上期所）"""
        return self.call(GoodsList(market, start, count))

    def download_mac_file(self, filename: str, filesize: int = 0, report_hook=None) -> bytearray:
        """MAC协议文件下载"""
        meta = self.call(FileList(filename))
        if not meta:
            return bytearray()

        size = filesize or meta['size']
        if not size:
            # 实测服务器对 tdxhy.cfg/block_gn.dat 等均返回 size=0（文件不存在或
            # 需要登录后的文件会话）；明确告警，避免调用方以为"下载到了空文件"。
            log.warning("MAC 文件 %s 元信息 size=0（flag=%s），无法下载", filename, meta.get('flag'))
            return bytearray()

        file_content = bytearray()
        one_chunk = 30000

        for seg in range(math.ceil(size / one_chunk)):
            start = seg * one_chunk
            piece = self.call(FileDownload(filename, seg + 1, start, one_chunk))
            if not piece:
                break
            raw = piece['content']
            # parser 现在返回 bytes（.dat 是二进制，GBK 往返会丢字节）
            file_content.extend(raw.encode('gbk', errors='replace') if isinstance(raw, str) else raw)
            if report_hook:
                report_hook(len(file_content), size)

        return file_content


class MacStandardClient(MacClient):
    """A 股行情客户端 — 连接行情主站（7709），覆盖 A 股 + 板块/K线/分时/成交。"""

    hosts = mac_hosts
    port = 7709


class MacExtendedClient(MacClient):
    """扩展市场客户端 — 连接扩展主站（7727），覆盖港股/美股/期货行情。"""

    hosts = mac_ex_hosts
    port = 7727
    is_extended = True
