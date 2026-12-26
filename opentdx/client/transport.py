import json
import socket
import threading
import time
import struct
import zlib
import functools
from enum import Enum
from opentdx.utils.log import log
from opentdx.utils.heartbeat import HeartBeatThread

# ── 协议常量 ──
CONNECT_TIMEOUT = 5.0
RSP_HEADER_FMT = '<IBIBHHH'
RSP_HEADER_LEN = struct.calcsize(RSP_HEADER_FMT)  # 16 bytes

# Native structured reply used by the Kagent gateway.  Requests still use the
# normal 10-byte TDX request header; the body is an envelope containing the
# original frame.  The reply is `TDXJ` + uint32 length + JSON document.
STRUCTURED_REQUEST_MSG_ID = 0x7FFE
STRUCTURED_REPLY_MAGIC = b"TDXJ"


# ── 响应解析辅助 ──

def _parse_header(head_buf: bytes) -> dict:
    """解析 16 字节响应头"""
    prefix, zipped, customize, unknown, msg_id, zipsize, unzip_size = struct.unpack(RSP_HEADER_FMT, head_buf)
    return {
        'prefix': prefix, 'zipped': zipped, 'customize': customize,
        'unknown': unknown, 'msg_id': msg_id,
        'zipsize': zipsize, 'unzip_size': unzip_size,
    }


def _recv_exact(client: socket.socket, size: int) -> bytes:
    """读取恰好 size 字节（TCP 一次 recv 可能只返回部分数据）。"""
    buf = bytearray()
    while len(buf) < size:
        chunk = client.recv(size - len(buf))
        if not chunk:
            raise ConnectionError("connection closed while receiving data")
        buf.extend(chunk)
    return bytes(buf)


def _recv_body(client: socket.socket, zipsize: int, unzip_size: int) -> bytes:
    """接收并可选解压响应体"""
    body = bytearray()
    remaining = zipsize
    while remaining > 0:
        chunk = client.recv(remaining)
        if not chunk:
            raise ConnectionError("connection closed while receiving body")
        body.extend(chunk)
        remaining -= len(chunk)
    # zipsize == unzip_size 时不解压（明文），否则 zlib 解压
    if zipsize != unzip_size:
        return zlib.decompress(body)
    return bytes(body)


# ── 重试策略 ──

class DefaultRetryStrategy:
    """指数退避重试：[0.1, 0.2, 0.4, 0.8] 秒"""
    def gen(self):
        base = 0.1
        for i in range(4):
            yield base * (2 ** i)


# ── 心跳计时器装饰器 ──

def heartbeat_timer(func):
    """在方法调用前后更新心跳最后确认时间戳，防止心跳超时断开"""
    @functools.wraps(func)
    def wrapper(self, *args, **kw):
        ht = self._t.heartbeat_thread
        if ht and ht.is_alive():
            ht.update_last_ack_time()
        return func(self, *args, **kw)
    return wrapper


def auto_retry(func):
    """自动重试装饰器：失败时断开重连并重试，最多 4 次指数退避"""
    @functools.wraps(func)
    def wrapper(self, *args, **kw):
        try:
            return func(self, *args, **kw)
        except Exception:
            if not self.auto_retry:
                if self.raise_exception:
                    raise
                return None

            log.debug("request failed, starting auto retry")
            last_exception = None
            for time_interval in self.retry_strategy.gen():
                try:
                    time.sleep(time_interval)
                    self.disconnect()
                    # 注意：client.connect 的第二个位置参数是 time_out，不是 port
                    self.connect(ip=self.ip)
                    ret = func(self, *args, **kw)
                    if ret is not None:
                        return ret
                except Exception as e:
                    last_exception = e
                    log.debug("retry failed: %s", e)

            if self.raise_exception:
                raise last_exception if last_exception else RuntimeError("auto retry exhausted")
            return None
    return wrapper


# 组合装饰器：心跳计时 + 自动重试
def update_last_ack_time(func):
    return auto_retry(heartbeat_timer(func))


# ── 工具函数 ──

def _paginate(fetch_fn, page_size, count, start=0, result_key='', prepend=False):
    """通用分页器

    Parameters
    ----------
    fetch_fn : callable(start, count) -> list
        分页获取函数
    page_size : int
        每页大小
    count : int
        总数量，0 表示获取全部
    start : int
        起始偏移
    result_key : str, optional
        如果 fetch_fn 返回 dict，指定提取哪个 key 作为列表
    prepend : bool
        True 表示「页序号越大数据越旧」（K 线 / 逐笔：start=0 是最新一页，
        页内升序）。此时把新页插到结果头部，保证最终仍按时间升序。
    """
    results = []
    remaining = count if count != 0 else float('inf')
    pages = 0
    while remaining > 0:
        pages += 1
        if pages > 10000:  # 防呆：异常服务器持续返回满页时终止，避免无限循环
            break
        req_count = min(remaining, page_size)
        part = fetch_fn(start, req_count)
        # dict 类型取 result_key，list 直接拼接
        items = part.get(result_key, part) if isinstance(part, dict) else part
        if prepend:
            results = list(items) + results
        else:
            results.extend(items)
        if len(items) < req_count:
            break
        remaining -= len(items)
        start += len(items)
    return results


def _normalize_code_list(code_list, code=None):
    if code is not None:
        return [(code_list, code)]
    if (isinstance(code_list, list) or isinstance(code_list, tuple)) \
            and len(code_list) == 2 and isinstance(code_list[0], (int, Enum)):
        return [code_list]
    return code_list


# ── 选服结果缓存 ──
# 进程级缓存: hosts 指纹 -> (缓存时间戳, ip, port)。避免每次 connect 重复并发探测。
_HOST_SELECT_TTL = 300.0  # 秒
_host_select_cache: dict[tuple, tuple[float, str, int]] = {}


# ── Transport ──

class Transport:
    hosts = []

    def __init__(self, multithread=False, heartbeat=False, auto_retry=False,
                 raise_exception=False):
        self.client = None
        self.ip = None
        self.port = None

        if multithread or heartbeat:
            self.lock = threading.Lock()
        else:
            self.lock = None
        self.heartbeat = heartbeat
        self.heartbeat_thread = None
        self._stop_event = threading.Event()  # 始终初始化，避免条件创建
        self.connected = False

        self.auto_retry = auto_retry
        self.retry_strategy = DefaultRetryStrategy()
        self.raise_exception = raise_exception

        self._heartbeat_callback = None

    # ── 公共 API ──

    def set_heartbeat_callback(self, callback):
        self._heartbeat_callback = callback

    # ── 连接 ──

    def connect(self, ip=None, port=7709, time_out=5, bind_port=None, bind_ip='0.0.0.0'):
        # 已连接则直接返回，防止重复创建
        if self.connected:
            return self

        if ip is None:
            ip, port = self._select_fastest_host(time_out)
        return self._connect(ip, port, time_out, bind_port, bind_ip)

    def _select_fastest_host(self, timeout=1):
        """并发探测主机延迟，返回最快可用 host。

        结果按 hosts 列表缓存 300 秒；同一进程内重复 connect 直接复用，
        无需再次并发探测。探测使用 daemon 线程，首个成功即返回，不等待
        最慢主机超时。
        """
        if not self.hosts:
            raise Exception("no available server")

        key = tuple((h[1], h[2]) for h in self.hosts)
        cached = _host_select_cache.get(key)
        if cached and time.time() - cached[0] < _HOST_SELECT_TTL:
            return cached[1], cached[2]

        infos = []
        lock = threading.Lock()

        def probe(host):
            client = None
            try:
                start_time = time.time()
                family = socket.AF_INET6 if ":" in host[1] else socket.AF_INET
                client = socket.socket(family, socket.SOCK_STREAM)
                client.settimeout(timeout)
                client.connect((host[1], host[2]))
                with lock:
                    infos.append({
                        'ip': host[1],
                        'port': host[2],
                        'time': time.time() - start_time,
                    })
            except Exception:
                pass
            finally:
                if client is not None:
                    try:
                        client.close()
                    except OSError:
                        pass

        # daemon 线程：不 join，首个成功即返回，其余探测后台自生自灭
        for host in self.hosts:
            threading.Thread(target=probe, args=(host,), daemon=True).start()

        deadline = time.time() + timeout
        while time.time() < deadline:
            with lock:
                if infos:
                    break
            time.sleep(0.02)

        with lock:
            if not infos:
                raise Exception("no available server")
            best = min(infos, key=lambda x: x['time'])

        _host_select_cache[key] = (time.time(), best['ip'], best['port'])
        return best['ip'], best['port']

    def _connect(self, ip, port=7709, time_out=CONNECT_TIMEOUT, bind_port=None, bind_ip='0.0.0.0'):
        self.client = socket.socket(
            socket.AF_INET6 if ":" in ip else socket.AF_INET,
            socket.SOCK_STREAM,
        )
        self.ip = ip
        self.port = port
        self.client.settimeout(time_out)
        log.debug("connecting to server : %s on port :%d", ip, port)

        try:
            if bind_port is not None:
                self.client.bind((bind_ip, bind_port))
            self.client.connect((ip, port))
        except socket.timeout as e:
            self._cleanup_client()
            log.debug("connection expired")
            if self.raise_exception:
                raise Exception("connection timeout error", e)
            return None
        except Exception as e:
            self._cleanup_client()
            if self.raise_exception:
                raise Exception("other errors", e)
            return None

        self.connected = True
        log.debug("connected!")

        if self.heartbeat and self._heartbeat_callback:
            self._start_heartbeat()

        return self

    def _cleanup_client(self):
        """安全关闭 socket 并重置状态"""
        if self.client:
            try:
                self.client.close()
            except OSError:
                pass
        self.client = None
        self.connected = False

    def _start_heartbeat(self):
        if not (self.heartbeat_thread and self.heartbeat_thread.is_alive()):
            self.heartbeat_thread = HeartBeatThread(
                self.client, self._stop_event, self._heartbeat_callback
            )
            self.heartbeat_thread.daemon = True
            self.heartbeat_thread.start()

    def disconnect(self):
        self._stop_event.set()

        if self.heartbeat_thread:
            self.heartbeat_thread.join(timeout=2)
            self.heartbeat_thread = None

        self._stop_event = threading.Event()  # 重置，允许重新连接

        if self.client:
            log.debug("disconnecting")
            try:
                self.client.shutdown(socket.SHUT_RDWR)
                self.client.close()
            except Exception as e:
                log.debug(str(e))
                if self.raise_exception:
                    raise Exception("disconnect err")
            finally:
                self.client = None
            self.connected = False
            log.debug("disconnected")

    # ── 发送 ──

    def send(self, data):
        if self.lock:
            with self.lock:
                return self._send(data)
        return self._send(data)

    def _send(self, data):
        if not self.client:
            log.debug("not connected")
            if self.raise_exception:
                raise Exception("not connected")
            return None

        try:
            sent = self.client.send(data)
            if sent != len(data):
                log.debug("send data error")
                if self.raise_exception:
                    raise Exception("send data error")
                return None

            head_buf = _recv_exact(self.client, RSP_HEADER_LEN)
            header = _parse_header(head_buf)
            body = _recv_body(self.client, header['zipsize'], header['unzip_size'])
            return body
        except Exception as e:
            log.warning("send error: %s", e)
            self.connected = False
            self._cleanup_client()
            if self.raise_exception:
                raise Exception("send error") from e

    # ── 结构化语义应答（opentdxd 原生；跳过 TDX 装配与 Python 二次解析）──

    def send_structured(self, request_frame):
        body = struct.pack("<H", STRUCTURED_REQUEST_MSG_ID) + request_frame
        if len(body) > 0xFFFF:
            raise ValueError("structured request exceeds the 16-bit TDX frame limit")
        frame = struct.pack("<BIBHH", 0x0C, 0, 1, len(body), len(body)) + body
        if self.lock:
            with self.lock:
                return self._send_structured(frame)
        return self._send_structured(frame)

    def _send_structured(self, frame):
        if not self.client:
            log.debug("not connected")
            if self.raise_exception:
                raise RuntimeError("not connected")
            return None
        try:
            self.client.sendall(frame)
            head = _recv_exact(self.client, 8)
            if head[:4] != STRUCTURED_REPLY_MAGIC:
                raise ConnectionError("unexpected structured reply magic")
            size = struct.unpack("<I", head[4:])[0]
            if size > 64 * 1024 * 1024:
                raise ConnectionError("structured reply exceeds 64 MiB limit")
            payload = _recv_exact(self.client, size)
            return json.loads(payload.decode("utf-8"))
        except Exception as e:
            log.warning("send structured error: %s", e)
            self.connected = False
            self._cleanup_client()
            if self.raise_exception:
                raise Exception("send structured error") from e
            return None

    # ── 文件下载 ──

    def download_file(self, fetch_fn, filename: str, filesize=0, report_hook=None):
        file_content = bytearray()
        current_downloaded_size = 0
        get_zero_length_package_times = 0
        while current_downloaded_size < filesize or filesize == 0:
            response = fetch_fn(filename, current_downloaded_size)
            if not response:
                break
            if response["size"] > 0:
                current_downloaded_size += response["size"]
                file_content.extend(response["data"])
                if report_hook is not None:
                    report_hook(current_downloaded_size, filesize)
            else:
                get_zero_length_package_times += 1
                if filesize == 0:
                    break
                elif get_zero_length_package_times > 2:
                    break
        return file_content
