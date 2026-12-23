# AutoDL GPU Watch

**默认使用普通实例。** 按地区、显卡型号、卡数、显存和预算找卡。只需 Python 3.10+，不用装第三方库，也不需要 Pro 开发者 Token。

> **第一次用？** [下载 ZIP](https://github.com/Hanwen-Jiang/autodl-gpu-watch/archive/refs/heads/main.zip) 并解压，Windows 双击 `login.cmd`，macOS 双击 `login.command`。首次验证需要自己复制一次网页 Authorization。选择保存后可以复用，失效时重新运行向导。
>
> **运行脚本默认离线预览。** `login` 只验证凭据，`--check` 只查库存和报价。只有你明确加上 `--execute` 才会提交收费请求。

## 第一次配置普通实例

### 1. 打开向导

如果双击没有打开，或你在 Linux 上使用，请在解压目录打开终端运行下面的命令。Windows 上可以把下文的 `python3` 换成 `py -3`。没有 Python 时可从 [Python 官网](https://www.python.org/downloads/)安装。

```bash
python3 autodl_gpu_watch.py login
```

向导会在默认浏览器打开 [AutoDL 官网](https://www.autodl.com/)。只在自己的电脑上使用自己的账号。如果已经打开了控制台，可以加 `--no-browser`。

### 2. 获取自己的网页 Authorization

| 步骤 | 操作 | 看哪里 |
| --- | --- | --- |
| ① | 登录 AutoDL，打开控制台里的普通实例列表 | 保持页面打开 |
| ② | Chrome 或 Edge 打开开发者工具 | Windows / Linux 按 `F12` 或 `Ctrl + Shift + I`，Mac 按 `⌘ + ⌥ + I` |
| ③ | 点 **网络（Network）**，选 **Fetch/XHR**，刷新页面 | 如果列表是空的，确认录制已开启，先打开网络面板再刷新 |
| ④ | 在过滤框输入 `/api/v1/instance`，点击对应的实例列表请求 | 在 **标头（Headers）** 确认请求网址属于 `https://www.autodl.com/`，请求方法为 `POST`。不要选 `OPTIONS` |
| ⑤ | 展开 **请求标头（Request Headers）**，找到 `authorization` | 只复制这一项的值。若值以 `Bearer ` 开头，保留它和后面的空格 |
| ⑥ | 回到向导，粘贴后回车 | 输入不会显示字符。看到“只读验证通过”后再决定是否保存 |

**这串值相当于当前网页登录凭据。** 不要发送给作者、其他人或 AI，不要贴到 Issue、聊天、截图、公开配置或代码里。不要复制 Cookie、整条 cURL 命令或导出 HAR。用完后请清除剪贴板。向导不读取浏览器存储或剪贴板，不会自动截取登录请求。

找不到请求标头时可以参考 [Chrome 开发者工具网络面板说明](https://developer.chrome.com/docs/devtools/network/reference#headers)。

### 3. 决定是否保存

- 输入 `y`：只读验证通过后，将凭据**明文**保存在当前用户目录 `~/.config/autodl-gpu-watch/web_auth`。macOS / Linux 的文件权限为 `600`。Windows 使用用户目录权限，请在个人电脑上使用。重新运行向导可更新失效的凭据。
- 直接回车：不保存新凭据。之后运行 `python3 autodl_gpu_watch.py --check --prompt` 即可在终端临时输入。已有文件不会被删除。
- 要取消本地保存，手动删除上述文件即可。删除本地副本不会撤销网页登录会话。如果凭据泄漏，请立即在平台处理会话安全，并核查订单。

普通实例凭据读取顺序为 `--prompt` 临时输入 → 环境变量 `AUTODL_WEB_AUTH` → 向导保存的文件 → 兼容旧版的 `~/.config/autodl/web_auth`。如果更新了文件却仍报错，请检查旧环境变量。验证时只向 `www.autodl.com` 发送查询，不会把凭据发到 GitHub。

### 4. 查价格和镜像

以下命令会联网读取账号或库存信息，但不创建实例。不想保存凭据时可分别加 `--prompt`。

```bash
python3 autodl_gpu_watch.py list
python3 autodl_gpu_watch.py images --filter PyTorch
python3 autodl_gpu_watch.py --regions bj-B,west --gpu "RTX 5090" --check
```

从 `images` 输出中选择所需镜像，记下 `base_image` 的值。如果过滤后为空，先去掉 `--filter PyTorch`。镜像名称用于辨认，配置中填写 ID。使用私有镜像时填写你已有的普通实例私有镜像 ID。

### 5. 配置抢卡条件

把 [examples/standard.example.json](examples/standard.example.json) 复制为解压目录下的 `config.json`，也可以在脚本旁边新建同名文本文件，复制下面的内容。将 `YOUR_IMAGE_ID` 换成上一步的镜像 ID。**不要往 JSON 里写 Authorization。**

```json
{
  "regions": ["bj-B", "west", "cq-A"],
  "gpu": ["RTX 5090", "RTX 4090"],
  "gpu_amount": 1,
  "min_vram": 24,
  "base_image": "YOUR_IMAGE_ID",
  "max_hourly_cny": "3.50",
  "extra_gib": 0,
  "max_disk_cny": "0.00",
  "auto_shutdown_hours": 2,
  "interval": 20,
  "max_minutes": 30
}
```

这个例子在北京 B、西北、重庆 A 组里先找 5090，再找 4090。整台实例每小时报价不超过 3.50 元，不额外扩盘。最多等待 30 分钟，成功后申请 2 小时定时关机。示例金额是用户设置的筛选条件，不是平台报价。

### 6. 先预览，再确认是否付费

```bash
python3 autodl_gpu_watch.py --config config.json
python3 autodl_gpu_watch.py --config config.json --check
```

第一条只打印预览，第二条查询一次。检查区域、卡数、镜像、价格和定时关机设置。确认愿意付费后，才运行下一条命令。

```bash
python3 autodl_gpu_watch.py --config config.json --execute
```

出现“平台已受理”后到控制台确认实例状态、费用和定时关机时间。按 `Ctrl+C` 只能停止本地轮询，不会关闭已创建的实例。

## 常见问题

| 现象 | 怎么处理 |
| --- | --- |
| 验证失败、HTTP 401 或 403 | 在官网登录自己的账号，刷新普通实例列表，重新复制最新值。确认没有误用 Pro Token |
| 看不到 Authorization | 选中已登录控制台发出的实例列表请求，展开请求标头。不要查看响应标头或预检请求 |
| 查询结果为 `null` | 当前搜索页内没有符合条件的候选。检查型号拼写、显存、价格和区域，也可调整 `--pages` |
| 提示已有运行中或待处理实例 | 用 `list` 查自己的普通实例，避免重复下单 |
| 想切换区域但不想改文件 | 使用 `--config config.json --regions west-C,nm-B` 覆盖配置中的区域列表 |
| 网页能用，脚本无法解析 | 普通实例使用网页控制台接口，非官方 SDK，接口字段可能变化。请不要上传原始响应排查 |

## 普通实例选项

使用 `python3 autodl_gpu_watch.py --help` 看全部命令，`python3 autodl_gpu_watch.py standard --help` 看详细选项。原先的 `standard` 写法仍可使用。JSON 字段使用下划线，命令行使用连字符。命令行选项覆盖整个同名配置项。配置文件不能启用付费执行或允许已有实例并存。

### 选择区域

`--regions` 可接收多个逗号分隔的区域组或具体代码，也可多次指定。默认 `all` 展开为下表的六组预设，共 15 个代码。预设不代表实时库存或平台完整地区列表。新区域可直接传入控制台使用的 `region_sign`。

| 区域组 | 预设代码 |
| --- | --- |
| `bj-B` | `bj-B1`、`bj-B2`、`bj-B3` |
| `west` | `west-B`、`west-C`、`west-D`、`west-E` |
| `cq-A` | `cq-A1` |
| `nm-B` | `nm-B1`、`nm-B2` |
| `beijing` | `beijing-A`、`beijing-B`、`beijing-D`、`beijing-E` |
| `foshan-A` | `foshan-A` |

例如优先找 5090，也接受 4090。只在指定地区和可见页中筛选，先按型号顺序，再按区域顺序尝试。型号精确匹配，不会把 5090 D 当作 5090。

```bash
python3 autodl_gpu_watch.py \
  --regions west-C,cq-A --regions nm-B,bj-B \
  --gpu "RTX 5090" --gpu "RTX 4090" \
  --gpu-amount 1 --min-vram 24 --pages 2 \
  --max-hourly-cny 3.50 --auto-shutdown-hours 2
```

| 选项 | 作用 |
| --- | --- |
| `--regions`、`--cluster` | 普通实例区域组及自定义代码，可混用、去重 |
| `--gpu` | 候选型号，默认 `RTX 5090` |
| `--gpu-amount` | 每台实例所需卡数，普通模式 1–8，默认 1 |
| `--min-vram` | 单卡显存下限，单位 GiB，默认 1 |
| `--pages` | 每轮查看的主机列表页数上限，1–10，默认 1 |
| `--base-image`、`--private-image` | 创建时二选一 |
| `--max-hourly-cny` | 整台实例的每小时预览报价上限，单位人民币，实际执行时必填 |
| `--extra-gib`、`--max-disk-cny` | 额外数据盘 GiB 和扩容日费上限，默认均为 0。扩容时必须给出正的日费上限 |
| `--auto-shutdown-hours` | 创建后申请定时关机，单位小时，0.1–720，按北京时间精确到分钟，默认不设置 |

报价筛选在客户端执行。平台可能在下单前更新价格，无法保证最终账单或总费用。定时关机是下单成功后的独立请求，未确认时程序返回 3，需立即到控制台核对。关机后仍可能产生存储费用，参见 [AutoDL 计费说明](https://www.autodl.com/docs/price/)。

## 轮询与异常处理

- `--interval` 默认为 15 秒，最小 5 秒。`--jitter` 默认为 0–3 秒的额外随机等待。限流时退避。
- `--timeout` 默认为 20 秒，控制单个请求。`--max-minutes` 默认为 180 分钟，限制发起抢卡的时间，不限制实例运行时间。`--max-attempts` 可限制轮数，默认 0 仅按时间限制。
- `--name` 设置新实例名称。`--quiet` 禁用终端铃声和 macOS 通知。
- 每轮创建前检查同一实例类型的活动和待处理实例。只有显式传入 `--allow-existing` 才允许并存。不要同时运行多份脚本，查重无法防止其他进程并发下单。
- 首次受理即停止。只对无匹配库存、明确资源不足和限流重试。网络中断、未知错误或缺少创建 ID 时停止，先核对控制台再决定是否重试。
- 成功回执位于 `~/.local/state/autodl-gpu-watch/`。不保存 API 原始响应、密码、Token 或启动命令。

退出码：`0` 成功，`1` 配置或接口错误，`2` 选项错误、无候选或达到轮询上限，`3` 实例已受理但定时关机未确认，`130` 用户中断。

## 可选的 Pro 模式

普通实例用户可跳过本节。仅 `create`、`power-on`、`pro-list` 使用 Pro 接口和开发者 Token。原来的 Pro 列表命令已改名为 `pro-list`，`list` 默认查询普通实例。凭据配置见 [AutoDL Pro API](https://www.autodl.com/docs/instance_pro_api/)，可使用环境变量 `AUTODL_DEV_TOKEN` 或单行文件 `~/.config/autodl/dev_token`。参考 [Pro 配置示例](examples/pro.example.json)。

`--dc any` 由平台调度，默认不限制数据中心。`beijing` 和 `west` 分别映射到 `beijingDC2` 和 `westDC3`。可以重复指定 `--dc` 或使用逗号，也可直接填写平台支持的其他数据中心 ID。多个 ID 作为同一请求提交，顺序不保证调度优先级。

```bash
python3 autodl_gpu_watch.py create --config examples/pro.example.json --dc west
python3 autodl_gpu_watch.py create --dc any --gpu-spec 5090-p --gpu-amount 1 \
  --cuda-from 128 --expand-disk-gb 0 --image-uuid YOUR_IMAGE_ID
python3 autodl_gpu_watch.py power-on --instance-uuid pro-example --max-minutes 15
```

- `--gpu-spec` 为单个 Pro 规格 ID，默认 `5090-p`。支持 1–4 张卡。Pro 的型号 ID 请查官方附录。
- `--image-uuid` 默认使用原工具的公共基础镜像。请按 GPU 和任务自行核对镜像中的驱动兼容性、CUDA 和框架版本。`--cuda-from 128` 限制主机驱动支持的 CUDA 下限，不能改变镜像里的软件版本。
- `--expand-disk-gb` 控制 Pro 系统盘扩容，0–500 GB，默认 0。`--start-cmd` 指定启动命令，开机时可覆盖原命令，预览隐藏命令内容。
- Pro 创建和开机没有本工具的预报价上限或定时关机选项。请在执行前核价并自行管理关机。已有实例开机通过 UUID 定位，不能改区。

## 离线测试

```bash
python3 -I -B -m unittest discover -s . -v
```

测试使用模拟接口，不申请实例。实际库存、字段和价格以平台为准。
