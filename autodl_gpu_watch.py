#!/usr/bin/env python3
"""AutoDL GPU Watch: multi-region Standard and Pro instance selection."""
from __future__ import annotations

import argparse
import getpass
import http.client
import json
import math
import os
import random
import re
import stat
import subprocess
import sys
import tempfile
import time
import warnings
import webbrowser
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

GIB = 1 << 30
REGION_CLUSTERS = {
    "bj-B": ["bj-B1", "bj-B2", "bj-B3"],
    "west": ["west-B", "west-C", "west-D", "west-E"],
    "cq-A": ["cq-A1"],
    "nm-B": ["nm-B1", "nm-B2"],
    "beijing": ["beijing-A", "beijing-B", "beijing-D", "beijing-E"],
    "foshan-A": ["foshan-A"],
}
PRO_DC = {"beijing": "beijingDC2", "west": "westDC3"}
PUBLIC_IMAGE = "base-image-l2t43iu6uk"
STANDARD_QUERY = dict(status=[], charge_type=[], sub_name="", unbind_sub_user=False)
STANDARD = {
    "images": "/api/v1/image/all",
    "instances": "/api/v1/instance",
    "machines": "/api/v1/user/machine/list",
    "quote": "/api/v1/order/price/preview",
    "online": "/api/v1/machine/check_machine_online",
    "order": "/api/v1/order/instance/create/payg",
    "timer": "/api/v1/instance/timed/shutdown",
}
PRO = {
    "balance": "/api/v1/dev/wallet/balance",
    "instances": "/api/v1/dev/instance/pro/list",
    "images": "/api/v1/dev/instance/pro/image/private/list",
    "create": "/api/v1/dev/instance/pro/create",
    "power-on": "/api/v1/dev/instance/pro/power_on",
}
NO_STOCK = {"ResourceNotEnough", "ResourceInsufficient", "InsufficientGPU", "NoAvailableGPU"}
THROTTLED = {"TooManyRequests", "RateLimitExceeded", "FrequencyLimit"}


class Stop(Exception):
    """Only messages generated locally may reach the terminal."""


class Retry(Exception):
    def __init__(self, limited=False):
        self.limited = limited


def require(ok, message="接口数据与预期不符，已停止。"):
    if not ok:
        raise Stop(message)


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value),
            "区域、镜像、规格或实例 ID 格式无效。")
    return value


def integer(value):
    require(type(value) is int and value >= 0)
    return value


def split_items(items):
    values = [x.strip() for arg in items for x in arg.split(",")]
    require(values and all(v and v.isprintable() for v in values), "请勿使用空白或控制字符。")
    return list(dict.fromkeys(values))


def parse_dc_list(items):
    values = split_items(items or ["any"])
    if "any" in values:
        require(len(values) == 1, "any 不可和指定数据中心混用。")
        return None
    standard_only = (REGION_CLUSTERS.keys() - PRO_DC.keys()) | {v for group in REGION_CLUSTERS.values() for v in group}
    require(not any(v in standard_only or v == "all" for v in values),
            "普通实例的区域代码请用 standard --regions。")
    return list(dict.fromkeys(identifier(PRO_DC.get(v, v)) for v in values))


def resolve_regions(items):
    codes = split_items(items or ["all"])
    if "all" in codes:
        require(len(codes) == 1, "all 不可和指定区域混用。")
        codes = list(REGION_CLUSTERS)
    require(not set(codes).intersection(PRO_DC.values()) and "any" not in codes,
            "Pro 数据中心请用 create --dc。")
    return list(dict.fromkeys(code for item in codes
                              for code in REGION_CLUSTERS.get(item, [identifier(item)])))


def build_create_body(a):
    body = {
        "req_gpu_amount": a.gpu_amount,
        "expand_system_disk_by_gb": a.expand_disk_gb,
        "gpu_spec_uuid": identifier(a.gpu_spec),
        "image_uuid": identifier(a.image_uuid),
        "cuda_v_from": a.cuda_from,
        "instance_name": a.name,
        "start_command": a.start_cmd,
    }
    dcs = parse_dc_list(a.dc)
    if dcs:
        body["data_center_list"] = dcs
    return body


def auth_file():
    return Path.home() / ".config" / "autodl-gpu-watch" / "web_auth"


def prompt_auth():
    """Read one value from an interactive terminal, never from a browser or clipboard."""
    require(sys.stdin.isatty(), "请在交互式终端运行。")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            value = getpass.getpass("粘贴你自己的 Authorization 值，输入不显示，按回车确认：")
    except (getpass.GetPassWarning, EOFError):
        raise Stop("无法隐藏输入，请在系统终端运行。") from None
    value = re.sub(r"^authorization\s*:\s*", "", value.strip(), flags=re.I)
    require(value.isascii() and value.isprintable() and len(value) <= 8192 and
            re.fullmatch(r"(?:[Bb]earer +)?[^\s:;{}\"']+", value),
            "只需一行 Authorization 值，请勿粘贴 Cookie、请求体或整条命令。")
    return value


def save_auth(token):
    path = auth_file()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not path.parent.is_symlink() and not path.is_symlink(), "不向链接路径写入凭据。")
    if os.name == "posix":
        folder = path.parent.stat()
        require(folder.st_uid == os.getuid() and not folder.st_mode & 0o077,
                "配置目录权限过宽，请运行 chmod 700 ~/.config/autodl-gpu-watch")
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent,
                                         delete=False) as f:
            temp = Path(f.name)
            f.write(token + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def login(a):
    require(sys.stdin.isatty(), "请在本机交互式终端运行 login。")
    print("普通实例配置向导 · 只查询实例，不会创建或启动实例。")
    print("1. 在自己的浏览器登录 https://www.autodl.com/ ，打开控制台的实例列表。")
    print("2. 打开开发者工具（Windows/Linux 按 F12，Mac 按 ⌘⌥I）。")
    print("3. 选择网络 Network → Fetch/XHR，刷新页面，点击 www.autodl.com 的实例列表请求。")
    print("4. 在标头 Headers → 请求标头 Request Headers 中复制 Authorization 的值。")
    print("   如果以 Bearer 开头，请保留前缀。不要复制 Cookie、cURL 或整份请求，不要发给其他人。")
    if not a.no_browser:
        try:
            webbrowser.open("https://www.autodl.com/")
        except (OSError, webbrowser.Error):
            print("请手动打开上面的网址。")
    token = prompt_auth()
    post = client(True, a.timeout, token=token)
    # Ask for a single page only. Do not display or persist any instance details.
    page = post("instances", dict(STANDARD_QUERY, page_index=1, page_size=10))
    require(isinstance(page, dict) and page.get("page_index") == 1 and
            isinstance(page.get("list"), list) and
            integer(page.get("result_total")) >= len(page["list"]),
            "未能确认凭据有效，未写入配置。")
    print("只读验证通过。请清除剪贴板中的凭据。")
    if os.getenv("AUTODL_WEB_AUTH", "").strip():
        print("注意：已设置 AUTODL_WEB_AUTH，后续命令将优先使用环境变量。")
    print("选择保存会将明文凭据写入 ~/.config/autodl-gpu-watch/web_auth 并替换该文件。")
    print("仅建议在本人独占且受保护的电脑上保存。")
    try:
        answer = input("保存到本机？[y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() in {"y", "yes"}:
        save_auth(token)
        print("已保存。下一步：python3 autodl_gpu_watch.py --check")
    else:
        print("未写入文件。可在单次查询时使用 python3 autodl_gpu_watch.py --check --prompt")
    return 0


def standard_list(post):
    fields = ("uuid", "name", "status", "region_sign", "snapshot_gpu_alias_name", "req_gpu_amount")
    return {"instances": [{k: row[k] for k in fields if type(row.get(k)) in (str, int)}
                          for row in pages(post, "instances", STANDARD_QUERY)]}


def base_images(post, keyword):
    rows = post("images", {"cpu_arch": ["x86"], "chip_corp": ["nvidia"]})
    if isinstance(rows, dict):
        rows = rows.get("list")
    require(isinstance(rows, list), "无法解析基础镜像列表，请核对控制台接口。")
    out = []
    for row in rows:
        require(isinstance(row, dict))
        uid = row.get("base_image_uuid") or row.get("image_uuid") or row.get("uuid")
        name = row.get("name") or row.get("image_name")
        if uid and isinstance(name, str) and keyword.casefold() in name.casefold():
            out.append({"base_image": identifier(uid), "name": name})
    return {"images": out}


def resolve_token(standard):
    env, file = (("AUTODL_WEB_AUTH", "web_auth") if standard else
                 ("AUTODL_DEV_TOKEN", "dev_token"))
    token = os.getenv(env, "").strip()
    if not token:
        path = Path.home() / ".config" / "autodl" / file
        if standard and (auth_file().exists() or auth_file().is_symlink()):
            path = auth_file()
        hint = "请运行 python3 autodl_gpu_watch.py login 或设置 AUTODL_WEB_AUTH" if standard else f"请配置 {env} 或 ~/.config/autodl/{file}"
        require(path.is_file() and not path.is_symlink(), hint)
        if os.name == "posix":
            require(not stat.S_IMODE(path.stat().st_mode) & 0o077, f"请先执行 chmod 600 {path}")
        try:
            token = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            raise Stop("无法读取凭据文件。") from None
    require(token and token.isascii() and token.isprintable(), f"请检查 {env}，必须为单行凭据。")
    return token


def client(standard, timeout, *, token=None):
    if token is None:
        token = resolve_token(standard)
    paths = STANDARD if standard else PRO
    host = "www.autodl.com" if standard else "api.autodl.com"
    headers = {"Authorization": token, "Content-Type": "application/json",
               "User-Agent": "autodl-gpu-watch/1.0", "Accept": "application/json"}
    if standard:
        headers.update(Origin="https://" + host, Referer="https://" + host + "/")
        if os.getenv("AUTODL_WEB_APPVERSION"):
            headers["appversion"] = os.environ["AUTODL_WEB_APPVERSION"]

    def post(op, body):
        conn = http.client.HTTPSConnection(host, timeout=timeout)
        try:
            conn.request("POST", paths[op], json.dumps(body).encode(), headers)
            response = conn.getresponse()
            if response.status == 429:
                raise Retry(True)
            require(response.status == 200, f"{op} 返回 HTTP {response.status}，已停止。")
            raw = response.read(4_000_001)
            require(len(raw) <= 4_000_000)
            data = json.loads(raw)
        except (OSError, ValueError, http.client.HTTPException, RecursionError):
            raise Stop(f"{op} 请求异常或响应无法解析。") from None
        finally:
            conn.close()
        require(isinstance(data, dict) and isinstance(data.get("code"), str))
        code = data["code"]
        if code == "Success":
            return data.get("data")
        if code in THROTTLED:
            raise Retry(True)
        if op in ("create", "power-on", "order") and code in NO_STOCK:
            raise Retry()
        raise Stop(f"{op} 返回未识别或不可重试的错误，请检查授权、配置和余额。")
    return post


def pages(post, op, query, limit=100):
    """Stop on malformed, duplicated or incomplete instance lists."""
    total = None
    seen = set()
    for i in range(1, limit + 1):
        page = post(op, dict(query, page_index=i, page_size=20))
        require(isinstance(page, dict) and integer(page.get("page_index")) == i)
        rows = page.get("list")
        n = integer(page.get("result_total"))
        require(isinstance(rows, list) and (total is None or total == n))
        total = n
        for row in rows:
            require(isinstance(row, dict))
            if op == "images":
                key = row.get("image_uuid")
            elif op == "machines":
                key = row.get("machine_id")
            else:
                key = row.get("uuid") or row.get("instance_uuid")
            require(identifier(key) not in seen)
            seen.add(key)
            require(len(seen) <= total)
            yield row
        if len(seen) == total:
            return
        require(rows)
    require(op == "machines", "实例过多，无法完成查重。")


def check_duplicates(post, standard):
    query = STANDARD_QUERY if standard else {}
    for row in pages(post, "instances", query):
        require(row.get("status") == "shutdown", "已有运行中、待处理或状态未知的实例，停止创建。")


def pro_list(post):
    balance = post("balance", {})
    require(isinstance(balance, dict))
    result = {"balance_cny": integer(balance.get("assets")) / 1000}
    for op, fields in [("instances", ("uuid", "instance_uuid", "name", "status", "region_sign", "gpu_spec_uuid")),
                       ("images", ("image_uuid", "name", "status"))]:
        result[op] = [{k: row[k] for k in fields if k in row and isinstance(row[k], str)}
                      for row in pages(post, op, {})]
    return result


def machine_query(a):
    return dict(charge_type="payg", region_sign="", region_sign_list=resolve_regions(a.regions),
                gpu_type_name=split_items(a.gpu or ["RTX 5090"]), gpu_idle_num=a.gpu_amount,
                gpu_idle_type="", default_order=True, machine_tag_name=[], mount_net_disk=False,
                cpu_arch=[], chip_corp=[], instance_disk_size_order="", date_range="",
                date_from="", date_to="", pay_price_order="")


def quote_body(mid, a):
    return dict(charge_type="payg", coupon_id_list=[], duration=1, machine_id=mid,
                num=a.gpu_amount, expand_data_disk=a.extra_gib * GIB)


def choose_machine(post, a):
    query = machine_query(a)
    gpus, regions = query["gpu_type_name"], query["region_sign_list"]
    candidates = [r for r in pages(post, "machines", query, a.pages)
                  if r.get("region_sign") in regions and r.get("gpu_name") in gpus
                  and r.get("payg") is True and integer(r.get("gpu_idle_num")) >= a.gpu_amount
                  and integer(r.get("gpu_memory")) >= a.min_vram * GIB
                  and integer(r.get("max_data_disk_expand_size")) >= a.extra_gib * GIB]
    candidates.sort(key=lambda r: (gpus.index(r["gpu_name"]), regions.index(r["region_sign"])))
    for row in candidates:
        mid = row["machine_id"]
        online = post("online", {"machine_id": mid})
        if isinstance(online, dict):
            online = online.get("online")
        require(type(online) is bool, "无法确认主机在线状态。")
        if not online:
            continue
        body = quote_body(mid, a)
        quote = post("quote", body)
        require(isinstance(quote, dict) and all(quote.get(k) == v and type(quote[k]) is type(v)
                for k, v in body.items() if k != "coupon_id_list"), "报价和请求不一致。")
        hourly = integer(quote.get("payg_price"))
        require(hourly > 0, "缺少有效报价。")
        disk = quote.get("data_disk_info") or {}
        require(isinstance(disk, dict))
        daily = integer(disk.get("data_disk_deal_daily_price", None if a.extra_gib else 0))
        if a.max_hourly_cny is not None and hourly > a.max_hourly_cny * 1000:
            continue
        if daily > a.max_disk_cny * 1000:
            continue
        return dict(machine_id=mid, region=row["region_sign"], gpu=row["gpu_name"],
                    gpu_amount=a.gpu_amount, gpu_hourly_cny=hourly / 1000, disk_daily_cny=daily / 1000)
    return None


def order_body(a, candidate):
    mid = candidate["machine_id"]
    return {
        "instance_info": dict(machine_id=mid, charge_type="payg", req_gpu_amount=a.gpu_amount,
                              base_image_uuid=a.base_image or "", private_image_uuid=a.private_image or "",
                              reproduction_uuid="", cg_application_uuid="", reproduction_id=0,
                              cg_application_info=dict(image_name="", current_version_id=0,
                                                       current_version="", image_id=0),
                              instance_name=a.name, expand_data_disk=a.extra_gib * GIB),
        "price_info": quote_body(mid, a),
    }


def notify_user(instance):
    """Best-effort terminal bell and macOS notification."""
    print("\a", end="", flush=True)
    if sys.platform == "darwin":
        try:
            subprocess.run(["osascript", "-e", f'display notification "{instance}" with title "AutoDL 已受理"'],
                           timeout=3, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass


def emit(data):
    print(json.dumps(data, ensure_ascii=False, indent=2), flush=True)


def save_receipt(info):
    folder = Path.home() / ".local" / "state" / "autodl-gpu-watch"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / f"receipt-{time.time_ns()}.json"
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"回执保存于 {path}", file=sys.stderr)


def acquire(post, a, deadline, now):
    standard = a.command == "standard"
    details = {}
    if standard:
        details = choose_machine(post, a)
        if details is None:
            raise Retry()
        body = order_body(a, details)
        op = "order"
    else:
        body = pro_body(a)
        op = a.command
    if now() >= deadline:
        raise TimeoutError
    if a.command != "power-on" and not a.allow_existing:
        check_duplicates(post, standard)
    if now() >= deadline:
        raise TimeoutError
    try:
        result = post(op, body)
        if op == "power-on":
            uid = a.instance_uuid
        elif isinstance(result, dict):
            uid = result.get("instance_uuid") or result.get("uuid")
        else:
            uid = result
        identifier(uid)
    except Stop as exc:
        raise Stop(f"{exc} 请先到控制台检查是否已有订单，未自动补单。") from None

    # Stop polling at first acceptance. Never retry a paid action due to a failed follow-up.
    info = dict(command=a.command, instance_uuid=uid, accepted_at=datetime.now(timezone.utc).isoformat(),
                **details)
    print(f"平台已受理 {uid}，请确认运行状态和费用。", flush=True)
    ok = True
    if standard and a.auto_shutdown_hours is not None:
        target = datetime.now(timezone(timedelta(hours=8))) + timedelta(hours=a.auto_shutdown_hours)
        at = target.strftime("%Y-%m-%d %H:%M")
        try:
            post("timer", {"instance_uuid": uid, "shutdown_at": at})
            info["shutdown_request_accepted_cst"] = at
        except (Retry, Stop):
            ok = False
            print("定时关机未确认，请立即在控制台手动设置。", file=sys.stderr)
    emit(info)
    try:
        save_receipt(info)
    except OSError:
        print("回执写入失败，请记录上方实例 ID，勿重复下单。", file=sys.stderr)
    if not a.quiet:
        notify_user(uid)
    return 0 if ok else 3


def poll_acquire(post, a, *, now=time.monotonic, sleep=time.sleep):
    deadline = now() + a.max_minutes * 60
    streak = 0
    attempt = 0
    while now() < deadline and (not a.max_attempts or attempt < a.max_attempts):
        attempt += 1
        try:
            return acquire(post, a, deadline, now)
        except TimeoutError:
            break
        except Retry as exc:
            if a.max_attempts and attempt >= a.max_attempts:
                break
            streak = min(streak + 1, 6) if exc.limited else 0
            delay = max(a.interval, min(a.interval * 2**streak, 120))
            delay = min(delay + random.uniform(0, a.jitter), deadline - now())
            if delay <= 0:
                break
            reason = "接口限流" if exc.limited else "暂无符合条件的资源"
            print(f"第 {attempt} 轮，{reason}，等待 {delay:.1f} 秒", file=sys.stderr, flush=True)
            sleep(delay)
    print(f"已达到等待或轮次上限，共尝试 {attempt} 次。", file=sys.stderr)
    return 2


def pro_body(a):
    if a.command == "create":
        return build_create_body(a)
    body = {"instance_uuid": identifier(a.instance_uuid), "payload": "gpu"}
    if a.start_cmd is not None:
        body["start_command"] = a.start_cmd
    return body


def budget(value):
    if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,3})?", value):
        raise argparse.ArgumentTypeError("金额请使用非负数，最多 3 位小数。")
    return Decimal(value)


def build_parser():
    p = argparse.ArgumentParser(allow_abbrev=False, description="AutoDL GPU Watch · 默认使用普通实例，省略 standard 即可。直接运行仅离线预览。",
                                epilog="首次配置用 login，查普通实例参数用 standard --help，查报价用 --check。")
    subs = p.add_subparsers(dest="command", required=True)
    subs.add_parser("regions", help="列出普通实例区域组、Pro 数据中心别名")
    setup = subs.add_parser("login", allow_abbrev=False, help="普通实例首次配置向导（只读验证）")
    setup.add_argument("--no-browser", action="store_true", help="不打开浏览器")
    ls = subs.add_parser("list", allow_abbrev=False, help="查看普通实例")
    images_cmd = subs.add_parser("images", allow_abbrev=False, help="查询普通实例基础镜像 ID")
    images_cmd.add_argument("--filter", default="", help="按名称过滤，例如 PyTorch")
    pro_ls = subs.add_parser("pro-list", allow_abbrev=False, help="查看 Pro 实例、私有镜像和余额")
    for cmd in (ls, images_cmd, setup, pro_ls):
        cmd.add_argument("--timeout", type=float, default=20)
    s = subs.add_parser("standard", allow_abbrev=False, help="普通实例，按区域和报价筛选")
    c = subs.add_parser("create", allow_abbrev=False, help="创建 Pro 实例")
    on = subs.add_parser("power-on", allow_abbrev=False, help="启动已有 Pro 实例")
    for cmd in (ls, images_cmd, s):
        cmd.add_argument("--prompt", action="store_true", help="本次运行隐藏输入网页 Authorization，不保存")
    for cmd in (s, c, on):
        cmd.add_argument("--config", help="本地 JSON 文件，命令行优先")
        modes = cmd.add_mutually_exclusive_group()
        modes.add_argument("--dry-run", action="store_true", help="离线预览（默认）")
        modes.add_argument("--execute", action="store_true", help="实际轮询并提交，可能产生费用")
        if cmd is s:
            modes.add_argument("--check", action="store_true", help="仅联网查询一次现货及报价")
        cmd.add_argument("--interval", type=float, default=15, help="轮询间隔，最少 5 秒")
        cmd.add_argument("--jitter", type=float, default=3, help="额外随机等待的秒数上限")
        cmd.add_argument("--timeout", type=float, default=20, help="单次请求超时秒数")
        cmd.add_argument("--max-minutes", type=float, default=180, help="轮询时限，不是租期")
        cmd.add_argument("--max-attempts", type=int, default=0, help="轮次上限，0 仅限时")
        cmd.add_argument("--quiet", action="store_true", help="禁用终端铃声和 macOS 通知")
        if cmd is not on:
            cmd.add_argument("--gpu-amount", type=int, default=1)
            cmd.add_argument("--name", default="autodl-gpu-watch")
            cmd.add_argument("--allow-existing", action="store_true", help="允许与已有活动实例并存")
        if cmd is not s:
            cmd.add_argument("--start-cmd", default="sleep 1" if cmd is c else None)
    s.add_argument("--regions", "--cluster", action="append", help="多组预设或区域代码，逗号分隔，可重复")
    s.add_argument("--gpu", action="append", help="精确型号，可重复。默认 RTX 5090")
    s.add_argument("--min-vram", type=int, default=1, help="单卡显存下限，GiB")
    s.add_argument("--extra-gib", type=int, default=0, help="扩容数据盘，GiB")
    s.add_argument("--pages", type=int, default=1, help="每轮读取的主机列表页数，1–10")
    s.add_argument("--max-hourly-cny", type=budget, help="整台实例每小时报价上限，执行时必填")
    s.add_argument("--max-disk-cny", type=budget, default=Decimal(0), help="扩容每日上限，默认 0 元")
    s.add_argument("--auto-shutdown-hours", type=float, help="成功后申请定时关机，0.1–720 小时")
    images = s.add_mutually_exclusive_group()
    images.add_argument("--base-image")
    images.add_argument("--private-image")
    c.add_argument("--dc", action="append", help="Pro 数据中心，可重复或逗号分隔。默认 any")
    c.add_argument("--gpu-spec", default="5090-p", help="Pro 规格 ID")
    c.add_argument("--image-uuid", default=PUBLIC_IMAGE)
    c.add_argument("--expand-disk-gb", type=int, default=0, help="Pro 系统盘扩容 GB，0–500")
    c.add_argument("--cuda-from", type=int, default=128, help="如 128 表示 CUDA 12.8")
    on.add_argument("--instance-uuid", required=True)
    on.add_argument("--payload", choices=["gpu"], default="gpu")
    return p


def with_config(argv):
    if not argv or argv[0] not in ("standard", "create", "power-on"):
        return argv
    probe = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    probe.add_argument("--config", action="append")
    flags, _ = probe.parse_known_args(argv[1:])
    if not flags.config:
        return argv
    require(len(flags.config) == 1, "只允许一个配置文件。")
    try:
        cfg = json.loads(Path(flags.config[0]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Stop("无法读取 JSON 配置。") from None
    common = {"interval", "jitter", "max_attempts", "max_minutes", "timeout"}
    fields = {
        "standard": {"regions", "gpu", "min_vram", "gpu_amount", "extra_gib", "pages", "name",
                     "max_hourly_cny", "max_disk_cny", "base_image", "private_image", "auto_shutdown_hours"},
        "create": {"dc", "gpu_spec", "gpu_amount", "image_uuid", "name", "expand_disk_gb", "cuda_from", "start_cmd"},
        "power-on": {"instance_uuid", "start_cmd"},
    }
    require(isinstance(cfg, dict) and set(cfg) <= common | fields[argv[0]],
            "配置含未知字段。凭据、执行开关和允许重复开机的选项不得写入配置。")
    explicit = {x.split("=")[0][2:].replace("-", "_") for x in argv[1:] if x.startswith("--")}
    if "cluster" in explicit:
        explicit.add("regions")
    if explicit & {"base_image", "private_image"}:
        explicit.update({"base_image", "private_image"})
    defaults = []
    for key, raw in cfg.items():
        if key in explicit:
            continue
        values = raw if isinstance(raw, list) and key in ("dc", "regions", "gpu") else [raw]
        require(values and all(type(v) in (str, int, float) for v in values), "配置值格式无效。")
        defaults.extend(f"--{key.replace('_', '-')}={v}" for v in values)
    return [argv[0], *defaults, *argv[1:]]


def main(argv=None):
    try:
        argv = list(sys.argv[1:] if argv is None else argv)
        if not argv or (argv[0].startswith("-") and argv[0] not in ("--help", "-h")):
            argv.insert(0, "standard")
        a = build_parser().parse_args(with_config(argv))
        if a.command == "regions":
            emit({"standard": REGION_CLUSTERS, "pro": PRO_DC})
            return 0
        require(0 < a.timeout <= 300, "请求超时应在 0 到 300 秒之间。")
        if a.command == "login":
            return login(a)
        if a.command == "pro-list":
            emit(pro_list(client(False, a.timeout)))
            return 0

        def connect(standard):
            if standard and a.prompt:
                return client(True, a.timeout, token=prompt_auth())
            return client(standard, a.timeout)

        if a.command in ("list", "images"):
            post = connect(True)
            emit(standard_list(post) if a.command == "list" else base_images(post, a.filter))
            return 0
        require(math.isfinite(a.interval) and a.interval >= 5 and 0 <= a.jitter <= 300 and
                0 < a.max_minutes <= 10080 and a.max_attempts >= 0, "轮询参数无效，间隔至少 5 秒。")
        if a.command != "power-on":
            require(1 <= a.gpu_amount <= (4 if a.command == "create" else 8), "GPU 数量超出范围。")
            require(a.name.isprintable() and len(a.name) <= 64, "实例名称无效。")
        standard = a.command == "standard"
        if standard:
            require(1 <= a.pages <= 10 and 1 <= a.min_vram and a.extra_gib >= 0, "页数、显存或磁盘设置无效。")
            if a.auto_shutdown_hours is not None:
                require(0.1 <= a.auto_shutdown_hours <= 720, "定时关机的小时数无效。")
            for image in (a.base_image, a.private_image):
                if image is not None:
                    identifier(image)
            query = machine_query(a)
            if a.check:
                choice = choose_machine(connect(True), a)
                emit({"read_only": True, "candidate": choice})
                return 0 if choice else 2
            if not a.execute:
                emit({"mode": "standard", "dry_run": True, "regions": query["region_sign_list"], "gpu": query["gpu_type_name"],
                      "gpu_amount": a.gpu_amount, "min_vram_gib": a.min_vram, "extra_gib": a.extra_gib,
                      "max_hourly_cny": str(a.max_hourly_cny) if a.max_hourly_cny is not None else None,
                      "max_disk_cny": str(a.max_disk_cny), "auto_shutdown_hours": a.auto_shutdown_hours,
                      "image": a.base_image or a.private_image})
                return 0
            require(a.base_image or a.private_image, "执行前请指定 --base-image 或 --private-image。")
            require((a.base_image or a.private_image) != "YOUR_IMAGE_ID", "请先用 images 查询并填写真实镜像 ID。")
            require(a.max_hourly_cny and a.max_hourly_cny > 0, "执行前请设置 --max-hourly-cny。")
            require(not a.extra_gib or a.max_disk_cny > 0, "扩容需设置 --max-disk-cny。")
        else:
            if a.command == "create":
                require(0 <= a.expand_disk_gb <= 500 and a.cuda_from > 0, "Pro 扩容或 CUDA 参数无效。")
            body = pro_body(a)
            if a.execute:
                require(body.get("image_uuid") != "YOUR_IMAGE_ID" and body.get("instance_uuid") != "pro-example",
                        "请先替换示例中的镜像或实例 ID。")
            if not a.execute:
                if "start_command" in body:
                    body["start_command"] = "[hidden]"
                emit({"dry_run": True, "endpoint": PRO[a.command], "body": body})
                return 0
        return poll_acquire(connect(standard), a)
    except Stop as exc:
        print(f"停止：{exc}", file=sys.stderr)
        return 1
    except Retry:
        print("查询遇到限流，请稍后再试。", file=sys.stderr)
        return 1
    except OSError:
        print("本地文件或输出异常。若已发送请求，请先核对控制台。", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断，请检查控制台是否存在已受理的订单。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
