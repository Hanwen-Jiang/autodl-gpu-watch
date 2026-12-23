# AutoDL GPU Watch

一个用 Python 标准库编写的 AutoDL 多区抢卡脚本。普通实例可以按区域、显卡型号、卡数、显存和报价筛选。Pro 实例可以指定多个数据中心创建，也可以轮询启动已有实例。

**默认只做离线预览。** 只有显式添加 `--execute` 才会提交创建或开机请求。请先看清计费方式。一次请求受理后脚本立即停止轮询，实例继续运行。

## 快速开始

使用 Python 3.10 或更高版本，无需安装第三方包。也可以单独下载 [autodl_5090_watch.py](autodl_5090_watch.py)。

```bash
git clone https://github.com/Hanwen-Jiang/autodl-gpu-watch.git
cd autodl-gpu-watch

python3 autodl_5090_watch.py regions
python3 autodl_5090_watch.py standard --regions bj-B,west,cq-A --gpu "RTX 5090" --min-vram 32
python3 autodl_5090_watch.py create --dc beijing,west --gpu-spec 5090-p
```

以上命令不需要凭据，也不联网。使用 `python3 autodl_5090_watch.py standard --help` 查看普通实例选项，或将 `standard` 换成 `create`、`power-on`。

## 选择实例类型

| 需求 | 命令 | 凭据 | 运行方式 |
| --- | --- | --- | --- |
| 普通实例，多区找卡、核报价 | `standard` | `AUTODL_WEB_AUTH` | 默认离线，`--check` 只读查询一次，`--execute` 轮询并提交 |
| 新建 Pro 实例 | `create` | `AUTODL_DEV_TOKEN` | 默认离线，`--execute` 执行 |
| 已有 Pro 实例开机 | `power-on` | `AUTODL_DEV_TOKEN` | 默认离线，`--execute` 执行 |
| 查看 Pro 余额、实例及私有镜像 | `list` | `AUTODL_DEV_TOKEN` | 联网只读，输出含个人账户信息，请勿公开 |
| 查看区域预设 | `regions` | 无 | 离线 |

普通实例模式使用 AutoDL 网页控制台接口，非官方 SDK，字段可能变化。Pro 模式依据 [AutoDL 容器实例 Pro API](https://www.autodl.com/docs/instance_pro_api/) 和[账户 API](https://www.autodl.com/docs/common_api/)。两种模式的凭据、区域代码和实例清单各自独立。请遵守平台使用规则和频率限制。

## 普通实例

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
python3 autodl_5090_watch.py standard \
  --regions west-C,cq-A --regions nm-B,bj-B \
  --gpu "RTX 5090" --gpu "RTX 4090" \
  --gpu-amount 1 --min-vram 24 --pages 2 \
  --max-hourly-cny 3.50 --auto-shutdown-hours 2
```

### 先查再买

配置自己的网页 Authorization 后，可以使用只读查询。没有符合条件的候选时，不能据此判断所有区域均已售罄。

```bash
python3 autodl_5090_watch.py standard --config examples/standard.example.json --check
```

实际创建前，必须选定基础镜像或私有镜像，并明确设置整机每小时报价上限。下例默认仍为预览，将镜像替换为自己的有效 ID 并核对参数后，才在末尾添加 `--execute`。

```bash
python3 autodl_5090_watch.py standard --config examples/standard.example.json \
  --base-image YOUR_IMAGE_ID --extra-gib 100 --max-disk-cny 1.50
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

## Pro 实例

`--dc any` 由平台调度，默认不限制数据中心。`beijing` 和 `west` 分别映射到 `beijingDC2` 和 `westDC3`。可以重复指定 `--dc` 或使用逗号，也可直接填写平台支持的其他数据中心 ID。多个 ID 作为同一请求提交，顺序不保证调度优先级。

```bash
python3 autodl_5090_watch.py create --config examples/pro.example.json --dc west
python3 autodl_5090_watch.py create --dc any --gpu-spec 5090-p --gpu-amount 1 \
  --cuda-from 128 --expand-disk-gb 0 --image-uuid YOUR_IMAGE_ID
python3 autodl_5090_watch.py power-on --instance-uuid pro-example --max-minutes 15
```

- `--gpu-spec` 为单个 Pro 规格 ID，默认 `5090-p`。支持 1–4 张卡。Pro 的型号 ID 请查官方附录。
- `--image-uuid` 默认使用原工具的公共基础镜像。请按 GPU 和任务自行核对镜像中的驱动兼容性、CUDA 和框架版本。`--cuda-from 128` 限制主机驱动支持的 CUDA 下限，不能改变镜像里的软件版本。
- `--expand-disk-gb` 控制 Pro 系统盘扩容，0–500 GB，默认 0。`--start-cmd` 指定启动命令，开机时可覆盖原命令，预览隐藏命令内容。
- Pro 创建和开机没有本工具的预报价上限或定时关机选项。请在执行前核价并自行管理关机。已有实例开机通过 UUID 定位，不能改区。

## 凭据与本地配置

凭据只通过环境变量或用户目录中的单行文件读取。环境变量优先。不要把凭据写入命令行、JSON 示例、公开日志或 Issue。

| 模式 | 环境变量 | 备用文件 |
| --- | --- | --- |
| 普通实例 | `AUTODL_WEB_AUTH` | `~/.config/autodl/web_auth` |
| Pro | `AUTODL_DEV_TOKEN` | `~/.config/autodl/dev_token` |

在 macOS 或 Linux 上，凭据文件应仅对本人开放，例如执行 `chmod 600 ~/.config/autodl/dev_token`。也可在 Bash 中临时读取凭据，避免将密钥写进历史记录。

```bash
read -rs -p 'AutoDL Pro Token: ' AUTODL_DEV_TOKEN
export AUTODL_DEV_TOKEN
python3 autodl_5090_watch.py list
unset AUTODL_DEV_TOKEN
```

[普通配置示例](examples/standard.example.json)和 [Pro 配置示例](examples/pro.example.json)可复制到仓库外修改。JSON 字段使用下划线，命令行参数使用连字符。同名命令行选项覆盖整个配置项，包括列表。配置不接受 `execute`、`allow_existing` 或凭据字段。只加载自己信任的文件，尤其是包含启动命令的配置。

## 轮询与异常处理

- `--interval` 默认为 15 秒，最小 5 秒。`--jitter` 默认为 0–3 秒的额外随机等待。限流时退避。
- `--timeout` 默认为 20 秒，控制单个请求。`--max-minutes` 默认为 180 分钟，限制发起抢卡的时间，不限制实例运行时间。`--max-attempts` 可限制轮数，默认 0 仅按时间限制。
- `--name` 设置新实例名称。`--quiet` 禁用终端铃声和 macOS 通知。
- 每轮创建前检查同一实例类型的活动和待处理实例。只有显式传入 `--allow-existing` 才允许并存。不要同时运行多份脚本，查重无法防止其他进程并发下单。
- 首次受理即停止。只对无匹配库存、明确资源不足和限流重试。网络中断、未知错误或缺少创建 ID 时停止，先核对控制台再决定是否重试。
- 成功回执位于 `~/.local/state/autodl-gpu-watch/`。不保存 API 原始响应、密码、Token 或启动命令。

退出码：`0` 成功，`1` 配置或接口错误，`2` 选项错误、无候选或达到轮询上限，`3` 实例已受理但定时关机未确认，`130` 用户中断。

## 离线测试

```bash
python3 -I -B -m unittest discover -s . -v
```

测试使用模拟接口，不申请实例。实际库存、字段和价格以平台为准。
