"""独立行情数据源包。

边界：本包可以依赖标准库、第三方行情库与 ``kagent.contracts`` 中的纯 DTO；
**不得** import ``kagent.config`` / ``kagent.paths`` / ``kagent.runtime`` /
``kagent.live`` / ``kagent.api`` / ``kagent.ivchannel`` / ``kagent.scanner_core``。
配置、可写根目录、日志/指标回调由上层在调用前注入或通过自有环境变量设置。

当前实现：历史 canonical 读取统一走 ``catalog.py``，所有实时/批量行情经
``gateway.py`` 连接本机 ``opentdxd``（全量语义缓存，无直连旁路），入库/归一化留在各自模块；新增跨层依赖
会被 tests/test_data_layer_isolation.py 直接拦下。
"""
