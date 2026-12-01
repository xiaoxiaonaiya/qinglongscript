#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# name: 众安积分-一条龙(换证+浏览+答题)
# cron: 41 13,20 * * *      # ★ 以面板 tasks 表为准（这里只是备忘）
"""
众安保险积分商城「全自动一条龙」（呆呆面板版，单文件）。
一个脚本、一个定时任务，按顺序做完，再汇总成**一条**推送。

  [0] 凭证兜底   login/check 探活 → refreshAccessKey 续期 →（过期则）YYB 全自动换证：
                 getCode(wx.login) + getPhoneNumber → POST miniapp/loginByPhone（必须 form）
                 → accessKey；再 quietauthorize 补 openId / openIdToken；再向易盾
                 /v4/apl/up 自动签发 ydToken（★ 2026-10-05 起已无需手机抓包）
                 ※ 永远执行（凭证是所有任务的入口），不受开关影响
  [1] 每日签到   POST joinMember（幂等；顺带拿到「每日进入会员页面」与「连续签到 N 天」奖励）
  [2] 浏览任务   GET browse/init → sleep → POST browse/complete
  [3] 领取积分   GET pendingPointsList → POST claimPendingPoints
  [4] 答题得红包 GET healthquiz/v2/home → AI 判题 → POST v2/answer
  末尾取一次 memberInfo 积分快照。

■ 默认开关：**全开**（签到 / 浏览 / 领取 / 答题，2026-10-08 起）
  想只做浏览+答题：CONFIG_ENABLE_SIGNIN / CONFIG_ENABLE_CLAIM 改 False，
  或设 ZHONGAN_ENABLE_SIGNIN=0 / ZHONGAN_ENABLE_CLAIM=0（env 优先）。
  ⚠️ 面板 env_vars 里**同名**变量会覆盖代码默认值 ⇒ 排查「本地对、线上错」先看启动行打印的实际值。

■ 账号来源（★ **唯一渠道** = 同目录 global_config.json）
  `middle_platform` = YYB 地址、`accounts[].alias` = 账号名、`accounts[].openid` = YYB ref、
  `accounts[].scripts.zhongan` = true 才跑（换路径：ZHONGAN_GLOBAL_CONFIG=/path/x.json）。
  刻意没有别的来源：无 env 名单、无逐项覆盖、无代码内默认账号 —— 单一真源，才不会
  「面板改了配置、脚本还按老路跑」；读不到 / 格式不对 / 一个都没启用 ⇒ 本次什么都不做（退出码 0）。
  凭证（accessKey + 指纹）来自 `~/.zhongan_cred.json`（按 alias 匹配）或运行时换证 ——
  那是**凭证**不是**账号名单**，两者职责不同。

■ 环境变量（全部可选；★ 面板 env_vars 里的同名变量会覆盖下面所有默认值）
  ZHONGAN_CRED_FILE / ZHONGAN_USE_GLOBAL_CONFIG=0（急停）/ ZHONGAN_GLOBAL_CONFIG=路径
  ZHONGAN_ENABLE_{SIGNIN,BROWSE,CLAIM,QUIZ}（默认全开 = 1/1/1/1）/ ZHONGAN_ENABLE_PUSH=0
  ZHONGAN_AUTO_LOGIN=0 / ZHONGAN_REFRESH_ON_ALIVE / ZHONGAN_SYNC_GLOBAL_CONFIG=0
  ZHONGAN_DWELL_MIN|_MAX（浏览停留秒，默认 16/20）/ ZHONGAN_TASK_GAP_MIN|_MAX / ZHONGAN_MAX_TASKS
  ZHONGAN_FP_AUTO_MINT=0 / ZHONGAN_FP_MINT_EVERY_RUN=0 /
  ZHONGAN_FP_UPLOAD_URL|_APP_ID|_SDK_VERSION|_VERSION_KEY|_TIMEOUT（易盾指纹服务）
  ZHONGAN_QUESTION_BANK / ZHONGAN_QUESTION_BANK_ENABLED=0 / ZHONGAN_UA / ZHONGAN_DRY_RUN=1
  QUIZ_ACTIVITY_CODE / QUIZ_ANSWER_STYLE / QUIZ_RETRY_ON_WRONG / ZHONGAN_QUIZ_REFERER /
  QUIZ_AI_BASE_URL / QUIZ_AI_API_KEY / QUIZ_AI_TIMEOUT /
  QUIZ_AI_MODEL（★ 候选池，逗号分隔；默认 Qwen3.8-Flash-Next,sensenova-6.8-flash-lite,auto,
                  DeepSeek-V4-Pro,DeepSeek-V4-Flash。★ 实际顺序由**答题前测速**决定）/
  QUIZ_AI_MAX_TOKENS（不设则按模型取：2048；sensenova-6.8 → 4096 —— 推理型给少了 content 直接为空）/
  QUIZ_AI_PROBE=0（关掉测速，退回纯按 QUIZ_AI_MODEL 顺序试）——
                    ★ 测速 = 拿**真题**并发赛马，谁先给出答案用谁（不是 ping）

■ 命令行（★ CLI 只关不启，从当前默认值出发 ⇒ 不加参数 = 全量四项都做）
  --only-login（只换证）/ --only-signin / --only-browse / --only-claim / --only-quiz /
  --only-daily（签到+浏览+领取，关答题）/ --skip-login / --dry-run / --fetch-only /
  --answers FILE（预设答案）/ --show（只看账号来源，不联网）

■ 本地持久化（两处，各写「自己那一格」）
  ① global_config.json ← `accounts[<alias>].zhongan`（openId / unionId / openIdToken 指纹）
     读-改-原子写（tmp + os.replace）；找不到同名 alias 就放弃，绝不新建账号条目；
     ★ **不写 accessKey** —— 它是登录凭证，而 global_config.json 不是 0600。
  ② zhongan_questions.json ← 题目 + 正确答案（首次运行自动建文件）
     答题时**先查题库**，命中直接用（不再调 AI）；未命中才问 AI。答对入库；
     答错而服务端告知正确答案 → 以服务端答案入库。
     ★ **只入库服务端确认过的答案**（答错倒扣分，题库不能自我强化错误）。

■ 两个容易搞反的判据（改这两处前先读）
  · 领取成功：认 `code=SUCCESS` + **复查待领列表是否被清空**；
    **不能**看 `totalClaimedPoints` / `claimedCount`（服务端实测不回这两个字段）。
  · 积分快照：`effectingPoints` 是**待生效**（不是「已生效」）、`pendingPoints` 恒 0 别用；
    正确映射 = 已生效 `totalPoints − effectingPoints`、待生效 `effectingPoints`。
    所以「总 3770（已生效 280 / 待生效 3490）」是真实状态，不是 bug。

■ 其它
  - 每一步都以服务端返回 + 复查为准，不打印假的「已完成」；需 App（zaapp://）/ 企业微信的
    任务无法脚本化，只在 `[2] 浏览任务` 明细里列「需人工 N 条」，汇总推送里不出现。
  - 本文件由 `_probe/build_all_in_one.py` 按行号合并三个脚本而来（函数体逐行原样抽取）：
    改动请改构建器再重生成，并跑 4 套 mock（test_zhongan_{all,login,points_daily,quiz}_mock.py）。
  - 详细取证 / 历史坑 / 面板运维：见 SKILL.md「众安积分商城任务自动化」。
"""

from __future__ import annotations

import json
import os
import random
import shutil
import stat
import subprocess
import sys
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import requests

# ===== 非敏感默认配置（环境变量优先） =====

HOST = "https://gwbk.zhongan.com"
ZADM_APP_ID = "wx5ff1b8e8261f39e1"          # 众安保险小程序
ZADM_CHANNEL = "1666"                       # 小程序渠道；8 = 公众号


CONFIG_DWELL_RANGE: Tuple[float, float] = (16.0, 20.0)
CONFIG_TASK_GAP_RANGE: Tuple[float, float] = (0.0, 0.0)
CONFIG_MAX_TASKS = 0                        # 0 = 不限
# ★ 2026-10-08：恢复全量（签到+领取已按用户要求重新打开）。
#   只做浏览+答题：把 SIGNIN / CLAIM 改回 False，或设 ZHONGAN_ENABLE_SIGNIN=0 / ZHONGAN_ENABLE_CLAIM=0。
CONFIG_ENABLE_SIGNIN = True
CONFIG_ENABLE_BROWSE = True
CONFIG_ENABLE_CLAIM = True
CONFIG_ENABLE_QUIZ = True

CONFIG_ACTIVITY_CODE = "QA2026_QW2026"
CONFIG_ANSWER_STYLE = "text"                # ★ 源码 onClick: re1(e1.value, e1.key)
                                            #   → answer 传选项**原文**，字母只用于样式
CONFIG_LETTER_ON_WRONG = False              # 兼容旧服务端（曾用字母判题）
# AI 判题端点（OpenAI 兼容），全部写死在代码里、env 可覆盖
# （QUIZ_AI_BASE_URL / QUIZ_AI_API_KEY / QUIZ_AI_MODEL / QUIZ_AI_MAX_TOKENS）
CONFIG_AI_BASE_URL = "https://api.hcnsec.cn/v1"
CONFIG_AI_API_KEY = "sk-vypbwrQLJf7rli1df5QQOZP5JaytTKkLJxXkFukviizyyUvF"
# ★ 候选模型池（逗号分隔）。★ **实际谁先答由答题前实测决定**（_race_pick 赛马），
#   这里的顺序只在「测速全挂」或 QUIZ_AI_PROBE=0 时充当兜底次序。
#   2026-10-23 实测（同一道真题「小暑三候·蟋蟀居壁」，服务端真值 A）：
#     sensenova-6.8-flash-lite 3.8s ✅  auto 5.8s ✅  Qwen3.8-Flash-Next 4.0s ✅
#     DeepSeek-V4-Flash 26.0s ✅  DeepSeek-V4-Pro 38.3s ✅
#   ★ DeepSeek-V4-Pro 名不副实：网关把它路由到 `self-dploy/DeepSeek-V4-Flash-Vision-Exp`，
#     并非 Pro 权重；且逐 token 极慢（短 prompt 探活仅 2.2s，真答一题 38.3s）。
#     ⇒ 答得对但慢 5~10 倍，交给测速自然排到最后，不会拖慢日常。
#   ★ 真正的兜底不是模型：答错时 do_quiz 拿到服务端 correctOption 并直接入库，下轮必命中。
CONFIG_AI_MODEL = ("Qwen3.8-Flash-Next,sensenova-6.8-flash-lite,auto,"
                   "DeepSeek-V4-Pro,DeepSeek-V4-Flash")
# ★ 推理型模型必须给够 max_tokens，否则思维链吃光预算、content 直接为空
#   （实测 reasoning：Qwen 约 270 → 1024 够；sensenova-6.8 约 1082 → **1024 不够**，抬到 4096）
CONFIG_AI_MAX_TOKENS = 2048
CONFIG_AI_MAX_TOKENS_BY_MODEL = {"sensenova-6.8-flash-lite": 4096}
# ★ 2026-10-23 用户要求：答题前先实测各模型的响应时长，挑**最快**的那个来答。
#   ★ 测法不是 ping：把**真题**并发发给所有候选，谁先给出有效答案谁胜出
#     （实测 ping 1.5s 的模型真答一题要 38s，ping 排序会把最慢的选成最快）。
CONFIG_AI_PROBE = True              # QUIZ_AI_PROBE=0 关掉（回到「纯按 CONFIG_AI_MODEL 顺序试」）
CONFIG_RETRY_ON_WRONG = False

# ---- 设备指纹（网易易盾，众安私有化部署）→ 自动签发 ydToken ----
#   ★ ydToken = 易盾 `/v4/apl/up` 返回的 `data.dt`；**`d`（设备数据）传空串照样签发**，
#     签发的 token 能通过 claimPendingPoints / answer 校验 ⇒ 已无需手机抓包。
CONFIG_FP_UPLOAD_URL = "https://wy-fingerprint-upload.zhongan.com/v4/apl/up"
CONFIG_FP_APP_ID = "c4b6344eb5024f4aad9be3c1f57e0531"   # vendors.js 里 Se1.CONFIG.appId
CONFIG_FP_SDK_VERSION = "2.0.8"                          # 字符串表 st1(444)
CONFIG_FP_VERSION_KEY = "74941061"                       # 字符串表 st1(446)
CONFIG_FP_TIMEOUT = 10
# ★ 每次运行都重铸 ydToken（默认开）。理由见 ensure_fingerprint 的注释：
#   ydToken 有服务端 TTL，旧值会让 joinMember（签到）/ claimPendingPoints（领取）
#   回 500「非法请求」；"有就不换" 会让 token 过期后**永久卡死**（只有缺 token 才补）。
CONFIG_FP_MINT_EVERY_RUN = True

# ---- 凭证管家 / 自动换证 ----
#   YYB 地址与每个账号的 ref **只来自 global_config.json**，代码里不再有兜底常量。
CONFIG_CRED_FILE = "~/.zhongan_cred.json"
CONFIG_AUTO_LOGIN = True                    # 凭证过期时自动换证
CONFIG_REFRESH_ON_ALIVE = True              # 凭证有效时也顺手续期

CONFIG_ENABLE_PUSH = True
CONFIG_DRY_RUN = False
CONFIG_REQUEST_TIMEOUT = 25
CONFIG_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.79(0x18004f26) "
    "NetType/4G Language/zh_CN miniProgram/wx5ff1b8e8261f39e1"
)
CONFIG_REFERER = f"https://servicewechat.com/{ZADM_APP_ID}/1465/page-frame.html"

# ===== 接口常量 =====

API_MALL = f"{HOST}/appapi/za-adam-mall/mall/points/currentUser"
API_TASKS = f"{API_MALL}/getPointsPendingTasks"
API_JOIN_MEMBER = f"{API_MALL}/joinMember"
API_MEMBER_INFO = f"{API_MALL}/memberInfo"
API_PENDING_LIST = f"{API_MALL}/pendingPointsList"
API_CLAIM = f"{API_MALL}/claimPendingPoints"
API_BOUNTY_TASK = f"{HOST}/dmapi/dm-bounty/api/bounty/task"
BROWSE_URL_PREFIX = "https://m.zhongan.com/gp/"

API_LOGIN_CHECK = f"{HOST}/dmapiv2/za-dm-insure/dm/user/v2/login/check"
API_REFRESH_KEY = f"{HOST}/appapi/dm-account/otp/refreshAccessKey"
API_LOGIN_BY_PHONE = f"{HOST}/appapi/dm-account/miniapp/loginByPhone"
API_QUIET_AUTHORIZE = f"{HOST}/appapi/dm-account/miniapp/quietauthorize"
API_AUTHORIZE = f"{HOST}/appapi/dm-account/wechat/authorize"
API_AUTH_CALLBACK = f"{HOST}/appapi/dm-account/wechat/authorizeCallback"

API_QUIZ = f"{HOST}/dmapi/dm-natty-front/api/healthquiz/v2"
API_QUIZ_HOME = f"{API_QUIZ}/home"
API_QUIZ_PREPARE = f"{API_QUIZ}/answer/prepare"   # ★ 交卷前必须先打，否则 1020
API_QUIZ_ANSWER = f"{API_QUIZ}/answer"

TASK_STATUS_DONE = 3                        # 3 = 今日已完成（按钮"明天继续"）
TASK_STATUS_TODO = 1                        # 1 = 待完成（按钮"去完成"）
OPTION_KEYS = ("A", "B", "C", "D")


# ===== env 小工具 =====


def _env(name: str, default: str = "") -> str:
    return str(os.getenv(name) or default).strip()


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name) or default)
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() in ("1", "true", "yes", "y", "on")


# ===== 运行时开关（env + 命令行） =====

CRED_FILE = os.path.expanduser(_env("ZHONGAN_CRED_FILE", CONFIG_CRED_FILE))

# ---- global_config.json 字段含义 ----
#   middle_platform = YYB 地址；accounts[].openid = 该账号 YYB ref（YYB 认 openid）
#   accounts[].alias = 账号名（按名取 accessKey/指纹）；scripts.zhongan = 启用开关
GLOBAL_CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "global_config.json")


def read_global_config() -> Dict[str, Any]:
    """读同目录 global_config.json；关掉/读不到/格式不对一律返回 {}（绝不影响主流程）。"""
    if not _env_bool("ZHONGAN_USE_GLOBAL_CONFIG", True):
        return {}
    path = _env("ZHONGAN_GLOBAL_CONFIG") or GLOBAL_CONFIG_PATH
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


GLOBAL_CONFIG_FILE = _env("ZHONGAN_GLOBAL_CONFIG") or GLOBAL_CONFIG_PATH
GLOBAL_CONFIG = read_global_config()

# ★ YYB 地址只认 global_config.json 的 middle_platform（无 env 覆盖、无代码兜底）
YYB_BASE = str(GLOBAL_CONFIG.get("middle_platform") or "").rstrip("/")
AUTO_LOGIN = _env_bool("ZHONGAN_AUTO_LOGIN", CONFIG_AUTO_LOGIN)
REFRESH_ON_ALIVE = _env_bool("ZHONGAN_REFRESH_ON_ALIVE", CONFIG_REFRESH_ON_ALIVE)

DWELL_MIN = _env_float("ZHONGAN_DWELL_MIN", CONFIG_DWELL_RANGE[0])
DWELL_MAX = max(DWELL_MIN, _env_float("ZHONGAN_DWELL_MAX", CONFIG_DWELL_RANGE[1]))
GAP_MIN = _env_float("ZHONGAN_TASK_GAP_MIN", CONFIG_TASK_GAP_RANGE[0])
GAP_MAX = max(GAP_MIN, _env_float("ZHONGAN_TASK_GAP_MAX", CONFIG_TASK_GAP_RANGE[1]))
MAX_TASKS = int(_env("ZHONGAN_MAX_TASKS") or CONFIG_MAX_TASKS)
ENABLE_SIGNIN = _env_bool("ZHONGAN_ENABLE_SIGNIN", CONFIG_ENABLE_SIGNIN)
ENABLE_BROWSE = _env_bool("ZHONGAN_ENABLE_BROWSE", CONFIG_ENABLE_BROWSE)
ENABLE_CLAIM = _env_bool("ZHONGAN_ENABLE_CLAIM", CONFIG_ENABLE_CLAIM)
ENABLE_QUIZ = _env_bool("ZHONGAN_ENABLE_QUIZ", CONFIG_ENABLE_QUIZ)

ACTIVITY_CODE = _env("QUIZ_ACTIVITY_CODE", CONFIG_ACTIVITY_CODE)
ANSWER_STYLE = _env("QUIZ_ANSWER_STYLE", CONFIG_ANSWER_STYLE).lower()
AI_BASE_URL = _env("QUIZ_AI_BASE_URL", CONFIG_AI_BASE_URL).rstrip("/")
AI_API_KEY = _env("QUIZ_AI_API_KEY", CONFIG_AI_API_KEY)
# ★ 2026-10-07：QUIZ_AI_MODEL 支持**逗号分隔的候选链**（按顺序试，见 CONFIG_AI_MODEL 注释）。
AI_MODELS = [m.strip() for m in _env("QUIZ_AI_MODEL", CONFIG_AI_MODEL).split(",") if m.strip()]
AI_MODEL = AI_MODELS[0] if AI_MODELS else CONFIG_AI_MODEL          # 主模型（兼容旧引用）
# QUIZ_AI_MAX_TOKENS 一旦显式设置 → 对所有模型生效；不设 → 按模型查 CONFIG_AI_MAX_TOKENS_BY_MODEL
_AI_MT_ENV = (_env("QUIZ_AI_MAX_TOKENS") or "").strip()
AI_MAX_TOKENS: Optional[int] = int(_AI_MT_ENV) if _AI_MT_ENV else None
# ★ 答题前测速（2026-10-23）：第一次要判题时并发「赛马」，谁最快给出答案就用谁。
AI_PROBE_ENABLED = _env_bool("QUIZ_AI_PROBE", CONFIG_AI_PROBE)
_AI_FAST_MODEL: Optional[str] = None          # 赛马选出的最快模型（进程内缓存，只赛一次）
# ★ 实测耗时 auto 5.2s / sensenova 8.6s / Qwen 16.7s；偶发卡满本值 = 到端点的读超时
AI_TIMEOUT = int(_env("QUIZ_AI_TIMEOUT") or 45)
RETRY_ON_WRONG = _env_bool("QUIZ_RETRY_ON_WRONG", CONFIG_RETRY_ON_WRONG)

# 设备指纹：ydToken 自动签发（env 可覆盖，便于 mock / 换私有化地址）
FP_UPLOAD_URL = _env("ZHONGAN_FP_UPLOAD_URL", CONFIG_FP_UPLOAD_URL)
FP_APP_ID = _env("ZHONGAN_FP_APP_ID", CONFIG_FP_APP_ID)
FP_SDK_VERSION = _env("ZHONGAN_FP_SDK_VERSION", CONFIG_FP_SDK_VERSION)
FP_VERSION_KEY = _env("ZHONGAN_FP_VERSION_KEY", CONFIG_FP_VERSION_KEY)
FP_TIMEOUT = int(_env("ZHONGAN_FP_TIMEOUT") or CONFIG_FP_TIMEOUT)
FP_AUTO_MINT = _env_bool("ZHONGAN_FP_AUTO_MINT", True)   # 0 = 关掉自动补发
FP_MINT_EVERY_RUN = _env_bool("ZHONGAN_FP_MINT_EVERY_RUN",
                              CONFIG_FP_MINT_EVERY_RUN)  # 0 = 已有就不换（旧行为）

ENABLE_PUSH = _env_bool("ZHONGAN_ENABLE_PUSH", CONFIG_ENABLE_PUSH)
DRY_RUN = _env_bool("ZHONGAN_DRY_RUN", CONFIG_DRY_RUN)
FETCH_ONLY = False
ANSWERS_FILE = ""
SHOW_ONLY = False

for _i, _arg in enumerate(sys.argv):
    if _arg == "--dry-run":
        DRY_RUN = True
    elif _arg == "--show":
        SHOW_ONLY = True
    elif _arg == "--skip-login":
        AUTO_LOGIN = False
    elif _arg == "--only-login":
        ENABLE_SIGNIN = ENABLE_BROWSE = ENABLE_CLAIM = ENABLE_QUIZ = False
    elif _arg == "--only-daily":
        ENABLE_QUIZ = False
    elif _arg == "--only-quiz":
        ENABLE_SIGNIN = ENABLE_BROWSE = ENABLE_CLAIM = False
    elif _arg == "--only-signin":
        ENABLE_SIGNIN, ENABLE_BROWSE, ENABLE_CLAIM = True, False, False
    elif _arg == "--only-browse":
        ENABLE_SIGNIN, ENABLE_BROWSE, ENABLE_CLAIM = False, True, False
    elif _arg == "--only-claim":
        ENABLE_SIGNIN, ENABLE_BROWSE, ENABLE_CLAIM = False, False, True
    elif _arg == "--fetch-only":
        FETCH_ONLY = True
    elif _arg == "--answers" and _i + 1 < len(sys.argv):
        ANSWERS_FILE = sys.argv[_i + 1]

REQUEST_TIMEOUT = CONFIG_REQUEST_TIMEOUT
USER_AGENT = _env("ZHONGAN_UA", CONFIG_UA)
REFERER = _env("ZHONGAN_QUIZ_REFERER", CONFIG_REFERER)
PUSH_TITLE = "众安积分·一条龙"


# ===== 凭证：缓存读写 / 探活 / 续期 / YYB 全自动换证 =====

def acc_ref(acc: Dict[str, str]) -> str:
    """这个账号的 YYB ref —— **只来自 global_config.json 的 accounts[].openid**。

    多账号必须靠它区分身份：YYB 的 `ref` 就是「哪个微信号」，
    若所有账号都用同一个 ref，第二个账号会拿第一个账号的身份去换证
    （结果：换回同一个人的 accessKey，多账号形同虚设）。
    """
    return str((acc or {}).get("yyb_ref") or "").strip()

PUSH_JS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testpush.js")
NODE_BIN = shutil.which("node") or "/usr/local/bin/node"
NODE_PATH_DIRS = ["/opt/daidai-panel/data/deps/nodejs/node_modules",
                  os.path.join(os.path.dirname(PUSH_JS), "node_modules"),
                  os.path.dirname(PUSH_JS)]


def _push_via_testpush(title: str, content: str) -> Tuple[bool, str]:
    """用 node 调同目录 testpush.js 推送。成功判定：退出码 0 且有 ✅ 且无「推送失败」。"""
    if not os.path.exists(PUSH_JS):
        return False, "同目录没有 testpush.js"
    if not os.path.exists(NODE_BIN):
        return False, f"找不到 node（{NODE_BIN}）"
    env = dict(os.environ)
    dirs = [d for d in NODE_PATH_DIRS if os.path.isdir(d)]
    if env.get("NODE_PATH"):
        dirs.append(env["NODE_PATH"])
    env["NODE_PATH"] = os.pathsep.join(dirs)
    try:
        res = subprocess.run([NODE_BIN, PUSH_JS, title, content],
                             cwd=os.path.dirname(PUSH_JS), env=env,
                             capture_output=True, text=True, timeout=90)
    except Exception as exc:  # noqa: BLE001
        return False, f"调用 testpush.js 失败：{exc}"
    out = ((res.stdout or "") + (res.stderr or "")).strip()
    ok = res.returncode == 0 and "✅" in out and "推送失败" not in out
    return ok, out


def push(title: str, content: str) -> bool:
    if not ENABLE_PUSH:
        print("🔕 [推送] 已关闭，跳过")
        return False
    ok, detail = _push_via_testpush(title, content)
    if ok:
        for line in detail.splitlines():
            s = line.strip()
            if s.startswith(("✅", "❌", "---")):
                print(f"📮 [推送] {s}")
        return True
    print(f"⚠️ [推送] 失败：{detail}")
    return False
def mask(secret: str) -> str:
    s = str(secret or "")
    return f"{s[:6]}...{s[-4:]}" if len(s) > 12 else "(空)"
def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
def new_session() -> requests.Session:
    s = requests.Session()
    s.trust_env = False          # 不走本机 http_proxy
    return s

def http(sess: requests.Session, method: str, url: str, *,
         headers: Optional[Dict[str, str]] = None,
         json_body: Optional[dict] = None,
         form_body: Optional[dict] = None,
         params: Optional[dict] = None,
         retries: int = 2, timeout: Optional[int] = None) -> requests.Response:
    """form_body 走 application/x-www-form-urlencoded（loginByPhone 必须用它）。"""
    last_exc: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            if method.upper() == "GET":
                return sess.get(url, headers=headers, params=params, timeout=timeout or REQUEST_TIMEOUT)
            if form_body is not None:
                return sess.post(url, headers=headers, params=params, data=form_body,
                                 timeout=timeout or REQUEST_TIMEOUT)
            return sess.post(url, headers=headers, params=params, json=json_body,
                             timeout=timeout or REQUEST_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < retries:
                time.sleep(2 + attempt * 2)
    raise RuntimeError(f"请求失败：{last_exc}")

def miniapp_headers(account: Optional[Dict[str, str]] = None,
                    referer: str = "https://m.zhongan.com/") -> Dict[str, str]:
    """小程序设备指纹 header 套装（少 openId 会「设备异常」）。"""
    acc = account or {}
    h = {
        "Accept": "*/*",
        "Accept-Encoding": "gzip,compress,br,deflate",
        "Content-Type": "application/json;charset=UTF-8",
        "User-Agent": CONFIG_UA,
        "Referer": referer,
        "Origin": referer.rstrip("/"),
        "t": "wechat_miniapp",
        "platform": "MINI_WECHAT",
        "appCode": "ZABXMiniApp",
        "channel": acc.get("channel") or ZADM_CHANNEL,
        "realChannelId": acc.get("real_channel_id") or "5",
    }
    if acc.get("access_key"):
        h["accessKey"] = acc["access_key"]
        h["zaLoginCookieKey"] = acc["access_key"]
    if acc.get("yd_token"):
        h["ydToken"] = acc["yd_token"]
    if acc.get("open_id"):
        h["openId"] = acc["open_id"]
    if acc.get("open_id_token"):
        h["openIdToken"] = acc["open_id_token"]
    if acc.get("union_id"):
        h["unionId"] = acc["union_id"]
    return h
def save_cache(data: Dict[str, Any]) -> bool:
    if DRY_RUN:
        print("🧪 [dry-run] 不写缓存")
        return False
    try:
        d = os.path.dirname(CRED_FILE)
        if d:
            os.makedirs(d, exist_ok=True)
        tmp = CRED_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)     # 0600
        os.replace(tmp, CRED_FILE)
        print(f"💾 已写缓存 {CRED_FILE}")
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️ 写凭证缓存失败：{exc}")
        return False
def upsert_cache(cache: Dict[str, Any], acc: Dict[str, str], source: str) -> None:
    put = {k: v for k, v in acc.items() if not k.startswith("_") and v not in (None, "")}
    put["source"] = source
    put["updated_at"] = int(time.time())
    accounts = cache.setdefault("accounts", [])
    for i, a in enumerate(accounts):
        if a.get("name") == put.get("name"):
            accounts[i] = {**a, **put}
            break
    else:
        accounts.append(put)
    cache["updated_at"] = int(time.time())
def login_check(sess: requests.Session,
                acc: Dict[str, str]) -> Tuple[Optional[bool], str]:
    """True=有效 / False=明确过期 / None=探不出来（别拦）。"""
    if not acc.get("access_key"):
        return False, "没有可用的 accessKey"
    try:
        resp = http(sess, "GET", API_LOGIN_CHECK, headers=miniapp_headers(acc),
                    params={"noToast": "true"}, retries=0)
    except Exception as exc:  # noqa: BLE001
        return None, f"探测请求失败：{exc}"
    if resp.status_code != 200:
        return None, f"HTTP {resp.status_code}"
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return None, "响应非 JSON"
    rc = data.get("returnCode")
    if rc == 200 and (data.get("result") or {}).get("accessKey"):
        return True, "凭证有效"
    if rc == 401 and "token" in str(data.get("returnMsg") or "").lower():
        return False, "accessKey 已过期（服务端返回 token失效）"
    return None, f"{rc} {data.get('returnMsg')}"
def refresh_access_key(sess: requests.Session,
                       acc: Dict[str, str]) -> Tuple[Optional[str], str]:
    """POST refreshAccessKey。返回 (新accessKey 或 None, 说明)。

    ⚠️ 必须 POST（GET → 415）。凭证未过期时才可能成功；已过期会回
       {"isSuccess":false,"message":"accessKey 过期","code":"400"}。
    """
    try:
        resp = http(sess, "POST", API_REFRESH_KEY, headers=miniapp_headers(acc),
                    json_body={"accessKey": acc.get("access_key", "")}, retries=1)
    except Exception as exc:  # noqa: BLE001
        return None, f"续期请求失败：{exc}"
    if resp.status_code != 200:
        return None, f"HTTP {resp.status_code}"
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return None, "响应非 JSON"
    if not data.get("isSuccess"):
        return None, str(data.get("message") or data.get("code") or "续期失败")
    val = data.get("value")
    new_key = ""
    if isinstance(val, str):
        s = val.strip()
        # 实测：服务端认为「无需换发」时回 "没有返回信息"（isSuccess 仍 true）
        # 语义 = key 不变、有效期已延长 → 当成成功，回原 key 让上层刷新 updated_at
        if s and ("没有返回" in s or "no info" in s.lower()):
            return acc.get("access_key", ""), "续期成功（服务端未换发新 key，有效期已延长）"
        new_key = s
    elif isinstance(val, dict):
        new_key = str(val.get("accessKey") or val.get("accessKeyStr")
                      or val.get("token") or "").strip()
    if not new_key:
        # isSuccess=true 但 value 结构不同：原样回显，方便人工核对
        return None, f"续期成功但未识别出新 key：{json.dumps(val, ensure_ascii=False)[:200]}"
    return new_key, "续期成功"
def yyb_get_code(sess: requests.Session, ref: str) -> Tuple[str, str]:
    """向 YYB(YYB-Code) 要一个众安小程序的 wx.login code。返回 (code, 说明)。

    ⚠️ 已知语义（来自 YYB-Code 排查记录）：
       - 账号 login_buffer 过期 → HTTP 409 + `account login_buffer expired; re-scan required`
         ⇒ 不是脚本问题，只能重新扫码登录 YYB（POST /qr → /qr/{id}/poll → /qr/{id}/confirm）
       - 连续快速调用会限频：`result.code` 变空串（`errMsg` 仍是 `login:ok`）
    """
    url = f"{YYB_BASE}/wxapp/getCode"
    try:
        resp = http(sess, "POST", url, headers={"Content-Type": "application/json"},
                    json_body={"ref": str(ref), "app_id": ZADM_APP_ID}, retries=1)
    except Exception as exc:  # noqa: BLE001
        return "", f"YYB 请求失败：{exc}"
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return "", f"YYB 响应非 JSON（HTTP {resp.status_code}）：{resp.text[:120]}"
    if resp.status_code == 409 or "login_buffer" in json.dumps(data, ensure_ascii=False):
        return "", f"账号登录态已失效（HTTP {resp.status_code}），需重新扫码登录 YYB"
    if data.get("code") != 0:
        return "", f"YYB 业务错误 {data.get('code')}：{data.get('msg')}"
    res = (data.get("data") or {}).get("result") or {}
    code = str(res.get("code") or "").strip()
    if not code:
        return "", f"YYB 未下发 code（{res.get('errMsg')}，多为限频，隔几秒再试）"
    return code, f"loginType={res.get('loginType')}"
def yyb_get_phone(sess: requests.Session, ref: str) -> Tuple[Dict[str, str], str]:
    """向 YYB 要「手机号授权」料：{code, encryptedData, iv, mobile}。返回 (料, 说明)。

    实测（2026-10-04）：data.result = {code, encryptedData, iv, cloud_id,
      data:'{"mobile":"138****xxxx",...}'}，手机号与小程序抓包完全吻合。
    ⚠️ 与 getCode 一样会限频，两次调用之间留点间隔。
    """
    url = f"{YYB_BASE}/wxapp/getPhoneNumber"
    try:
        resp = http(sess, "POST", url, headers={"Content-Type": "application/json"},
                    json_body={"ref": str(ref), "app_id": ZADM_APP_ID}, retries=1)
    except Exception as exc:  # noqa: BLE001
        return {}, f"YYB 请求失败：{exc}"
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return {}, f"YYB 响应非 JSON（HTTP {resp.status_code}）：{resp.text[:120]}"
    if resp.status_code == 409 or "login_buffer" in json.dumps(data, ensure_ascii=False):
        return {}, f"账号登录态已失效（HTTP {resp.status_code}），需重新扫码登录 YYB"
    if data.get("code") != 0:
        return {}, f"YYB 业务错误 {data.get('code')}：{data.get('msg')}"
    res = (data.get("data") or {}).get("result") or {}
    code = str(res.get("code") or "").strip()
    if not code or not res.get("encryptedData"):
        return {}, f"YYB 未下发手机号料（多为限频，隔几秒再试）"
    mobile = ""
    try:
        mobile = str((json.loads(res.get("data") or "{}") or {}).get("mobile") or "")
    except Exception:  # noqa: BLE001
        pass
    return {"code": code,
            "encryptedData": str(res.get("encryptedData") or ""),
            "iv": str(res.get("iv") or ""),
            "mobile": mobile}, f"手机号 {mobile or '?'}"
def _login_by_phone_headers(acc: Dict[str, str]) -> Dict[str, str]:
    """loginByPhone 专用 header（源码 login 页默认套装；accessKey 此时为空）。"""
    ch = acc.get("channel") or ZADM_CHANNEL
    return {
        "Accept": "*/*",
        "User-Agent": CONFIG_UA,
        # ★ 必须是表单编码；JSON 会被服务端忽略，回 400 channel shouldn't be blank
        "Content-Type": "application/x-www-form-urlencoded",
        "accessKey": "",
        "appCode": "",
        "channel": ch,
        "realChannelId": ch,
        "platform": "MINI_WECHAT",
        "t": "ios",
        "unionLogin": "",
        "Referer": f"https://servicewechat.com/{ZADM_APP_ID}/1465/page-frame.html",
    }

def try_auto_login(sess: requests.Session,
                   acc: Dict[str, str]) -> Tuple[bool, str, str]:
    """YYB 双 code → POST /appapi/dm-account/miniapp/loginByPhone → 新 accessKey。

    返回 (成功?, 新accessKey, 说明)。★ 2026-10-04 已实测打通（无需人工介入）：
      · getCode（ref 由 acc_ref(acc) 选，多账号各用自己身份）→ wx.login code
      · getPhoneNumber → phoneNumberCode + encryptedData + iv
      · loginByPhone（form-urlencoded）→ value.accessKey，且立刻可用于 memberInfo
    """
    if not YYB_BASE or not acc_ref(acc):
        return False, "", "① global_config.json 缺 middle_platform 或该账号没有 openid（YYB ref），无法换证"
    login_code, why1 = yyb_get_code(sess, acc_ref(acc))
    if not login_code:
        return False, "", f"① YYB 取 wx.login code 失败：{why1}"
    print(f"    · wx.login code = {login_code[:8]}...")

    phone, why2 = yyb_get_phone(sess, acc_ref(acc))
    if not phone.get("code"):
        return False, "", f"① YYB 取手机号料失败：{why2}"
    print(f"    · {why2}")

    form = {
        "code": login_code,
        "phoneNumberCode": phone["code"],
        "encryptedData": phone["encryptedData"],
        "iv": phone["iv"],
        "channel": acc.get("channel") or ZADM_CHANNEL,
        "ticket": "",
        "bizOrigin": "default-wechat-miniprogram",
        "extraInfo": json.dumps(
            {"positionKey": "", "openLinkId": "", "source": "sso",
             "innerBizOrigin": "default-wechat-miniprogram"}, separators=(",", ":")),
    }
    try:
        resp = http(sess, "POST", API_LOGIN_BY_PHONE,
                    headers=_login_by_phone_headers(acc), form_body=form, retries=0)
    except Exception as exc:  # noqa: BLE001
        return False, "", f"② loginByPhone 请求失败：{exc}"
    if resp.status_code != 200:
        return False, "", f"② loginByPhone HTTP {resp.status_code}：{resp.text[:120]}"
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        return False, "", f"② loginByPhone 响应非 JSON：{resp.text[:120]}"

    if body.get("isSuccess"):
        val = body.get("value")
        if isinstance(val, dict):
            new_key = str(val.get("accessKey") or "").strip()
            nick = val.get("phone") or val.get("nickName") or ""
        else:
            new_key, nick = str(val or "").strip(), ""
        if new_key:
            print(f"    · loginByPhone ✅ accessKey={new_key[:12]}...（{nick}）")
            return True, new_key, "自动重登成功"
        return False, "", f"② loginByPhone 成功但无 accessKey：{json.dumps(body, ensure_ascii=False)[:200]}"

    msg = body.get("message") or body.get("returnMsg") or body.get("code") or ""
    hint = ""
    if "code" in str(msg) and "无效" in str(msg):
        hint = "（code 已被消耗/失效：wx.login code 与手机号 code 必须同批获取并立即使用）"
    elif "channel" in str(msg):
        hint = "（channel 传参异常：确认 body 内 channel 有值且用表单编码）"
    return False, "", f"② loginByPhone 拒绝：{msg}{hint}"




def load_cred_cache() -> List[Dict[str, str]]:
    """读取凭证管家维护的缓存；读不到就返回 []（缓存缺失/损坏绝不影响主流程）。"""
    try:
        with open(CRED_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001
        return []
    out: List[Dict[str, str]] = []
    for a in (data.get("accounts") if isinstance(data, dict) else None) or []:
        if not isinstance(a, dict) or not a.get("access_key"):
            continue
        out.append({
            "name": a.get("name") or f"账号{len(out) + 1}",
            "access_key": a.get("access_key", ""),
            "yd_token": a.get("yd_token", ""),
            "open_id": a.get("open_id", ""),
            "open_id_token": a.get("open_id_token", ""),
            "union_id": a.get("union_id", ""),
            "channel": a.get("channel") or ZADM_CHANNEL,
            "real_channel_id": a.get("real_channel_id") or "5",
            "yyb_ref": str(a.get("yyb_ref") or ""),
        })
    return out


def accounts_from_global(cfg: Dict[str, Any],
                         cache: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """按 global_config.json 的账号清单生成账号列表。

    ★ ref 直接取该账号的 `openid`（YYB 中台就是按 openid 记账号的，实测可用）。
    ★ 凭证（accessKey / openId / openIdToken / unionId）从凭证缓存**按 name 取**；
      缓存里没有就留空壳，交给 [0] 凭证兜底自动换证补上。
    ★ `scripts.zhongan == false` 的账号**直接跳过**（未启用）。
    """
    by_name = {a.get("name"): a for a in cache if a.get("name")}
    out: List[Dict[str, str]] = []
    skipped: List[str] = []
    for i, item in enumerate(cfg.get("accounts") or []):
        if not isinstance(item, dict):
            continue
        name = str(item.get("alias") or "").strip() or f"账号{i + 1}"
        scripts = item.get("scripts")
        # scripts 缺失/不是对象时按「启用」处理，避免配置不完整导致静默不跑
        enabled = True if not isinstance(scripts, dict) else bool(scripts.get("zhongan"))
        if not enabled:
            skipped.append(name)
            continue
        acc = dict(by_name.get(name) or {})
        acc["name"] = name
        acc["yyb_ref"] = str(item.get("openid") or "").strip()
        acc.setdefault("access_key", "")
        acc.setdefault("yd_token", "")
        acc.setdefault("open_id", "")
        acc.setdefault("open_id_token", "")
        acc.setdefault("union_id", "")
        # 凭证缓存没有指纹时，回退读 global_config 的 zhongan 分区
        # （那是 quietauthorize 换来的，会被 sync_fingerprint_to_global 写回去）
        sect = item.get(GLOBAL_SECTION) if isinstance(item.get(GLOBAL_SECTION), dict) else {}
        for ck, gk in (("open_id", "openId"), ("union_id", "unionId"),
                       ("open_id_token", "openIdToken"), ("yd_token", "ydToken")):
            if not acc.get(ck) and sect.get(gk):
                acc[ck] = str(sect[gk])
        acc["channel"] = acc.get("channel") or ZADM_CHANNEL
        acc["real_channel_id"] = acc.get("real_channel_id") or "5"
        out.append(acc)
    if skipped:
        print(f"⏭️  global_config.json：{len(skipped)} 个账号未启用众安"
              f"（scripts.zhongan=false）→ 跳过 {'、'.join(skipped)}")
    return out


def load_accounts() -> List[Dict[str, str]]:
    """账号解析：**唯一渠道 = 同目录 global_config.json**。

    名单、启用开关、每个账号的 YYB ref 全部来自它（`accounts[].alias` / `openid` /
    `scripts.zhongan`）。刻意**不再支持** env 名单、逐项 env 覆盖、代码内默认账号：
    单一真源才不会「面板改了配置但脚本还在按老路跑」。
    凭证（accessKey + 小程序指纹）从 `~/.zhongan_cred.json` **按 alias 匹配**取，
    取不到就留空壳，交给 [0] 凭证兜底自动换证补齐。
    """
    return accounts_from_global(GLOBAL_CONFIG, load_cred_cache())
# ===== 本地持久化：指纹回写 global_config.json + 答题题库 =====

SYNC_GLOBAL_CONFIG = _env_bool("ZHONGAN_SYNC_GLOBAL_CONFIG", True)
GLOBAL_SECTION = "zhongan"          # 对应 global_config 里的 scripts.zhongan


def save_global_account_section(alias: str, section: str,
                                payload: Dict[str, Any]) -> bool:
    """把某个脚本的私有参数写进 global_config.json 的 accounts[].<section>。

    ★ 写前**重新读一遍**最新文件（别的脚本可能刚写过），只替换目标账号那一格，
      其余键原样保留；再走 tmp + os.replace 原子替换。
    ★ 找不到同名 alias 就**放弃写**（绝不新建账号条目，避免和其他脚本打架）。
    ★ 目标内容与现有完全一致时直接跳过写入，避免无谓改动共享文件。
    """
    if not SYNC_GLOBAL_CONFIG or not alias or not section:
        return False
    path = GLOBAL_CONFIG_FILE
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or not isinstance(data.get("accounts"), list):
            return False
        target = None
        for item in data["accounts"]:
            if isinstance(item, dict) and str(item.get("alias") or "") == alias:
                target = item
                break
        if target is None:
            print(f"    ⚠️ [配置回写] global_config.json 里没有 alias={alias}，跳过")
            return False
        old = target.get(section) if isinstance(target.get(section), dict) else {}
        new_sect = dict(old)
        new_sect.update(payload)
        if new_sect == old:
            return False
        target[section] = new_sect
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        print(f"    💾 已回写 global_config.json · accounts[{alias}].{section}"
              f"（{', '.join(sorted(payload))}）")
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"    ⚠️ [配置回写] 失败（不影响主流程）：{exc}")
        return False


def sync_fingerprint_to_global(account: Dict[str, str]) -> bool:
    """把该账号的小程序会话指纹写进 global_config 的 zhongan 分区。

    ★ 只写 openId / unionId / openIdToken 三个**指纹**字段（外加元信息）——
      **不写 accessKey**：它是登录凭证，而 global_config.json 不是 0600，
      写进去等于把凭证降级成全局可读；accessKey 继续只存在 ~/.zhongan_cred.json。
    """
    payload = {
        "openId": str(account.get("open_id") or ""),
        "unionId": str(account.get("union_id") or ""),
        "openIdToken": str(account.get("open_id_token") or ""),
        "channel": str(account.get("channel") or ZADM_CHANNEL),
        "realChannelId": str(account.get("real_channel_id") or "5"),
        "updatedAt": _now(),
    }
    # ★ ydToken 是**独立指纹服务**签发的（wy-fingerprint-upload.zhongan.com），
    #   quietauthorize 拿不到；只有账号自己带时才更新，避免把已有的值抹成空。
    if account.get("yd_token"):
        payload["ydToken"] = str(account["yd_token"])
    if not (payload["openId"] and payload["openIdToken"]):
        return False
    return save_global_account_section(str(account.get("name") or ""),
                                       GLOBAL_SECTION, payload)


# ---- ② 答题题库（题目 + 正确答案）----
#   ★ 铁律：只收服务端确认过的答案（wrongPoints 是倒扣的，题库不能自我强化错误）。
#   优先级：--answers 预设 > 题库 > AI 判题。
BANK_FILE = os.path.expanduser(
    _env("ZHONGAN_QUESTION_BANK",
         os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "zhongan_questions.json")))
BANK_ENABLED = _env_bool("ZHONGAN_QUESTION_BANK_ENABLED", True)
_BANK: Optional[Dict[str, Any]] = None


def bank_load() -> Dict[str, Any]:
    """读题库（进程内缓存一次）；文件不存在或坏了都按空库处理，绝不抛。"""
    global _BANK
    if _BANK is None:
        data: Dict[str, Any] = {}
        try:
            with open(BANK_FILE, encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                data = loaded
        except FileNotFoundError:
            pass
        except Exception as exc:  # noqa: BLE001
            print(f"    ⚠️ [题库] 读取失败，按空库处理：{exc}")
        if not isinstance(data.get("questions"), dict):
            data["questions"] = {}
        # ★ 文件里只留 questions 一棵树：顶层不再写 version / updatedAt 之类的元信息；
        #   顺手把旧格式遗留在顶层的键清掉，保证人工打开时看到的**只有题目和答案**。
        for extra in [k for k in data if k != "questions"]:
            data.pop(extra, None)
        _BANK = data
    return _BANK


def bank_save() -> bool:
    """原子写回题库。"""
    if not BANK_ENABLED or _BANK is None:
        return False
    try:
        tmp = BANK_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(_BANK, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, BANK_FILE)
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"    ⚠️ [题库] 写入失败：{exc}")
        return False


def bank_ensure_file() -> None:
    """首次运行就把题库文件建出来（带表头的空壳），便于人工查看。"""
    if not BANK_ENABLED or os.path.exists(BANK_FILE):
        return
    bank_load()
    if bank_save():
        print(f"    📁 已创建题库文件 {BANK_FILE}")


def bank_lookup(qid: Any, options: Optional[Dict[str, str]] = None) -> str:
    """查这道题已确认的正确答案；没有就返回空串。"""
    if not BANK_ENABLED:
        return ""
    rec = bank_load()["questions"].get(str(qid))
    if not isinstance(rec, dict):
        return ""
    ans = str(rec.get("answer") or "").strip().upper()
    if not ans or (options and ans not in options):
        return ""
    return ans


def _opt_key(question: Dict[str, Any], value: Any) -> str:
    """把「选项字母」或「选项原文」统一成**字母**（题库一律按字母存）。

    ★ 服务端 `correctOption` 返回的是**原文**（如 "正确"），而选项字典的 key 是字母；
      不归一化的话题库里存的是原文，下次 `bank_lookup` 返回值不在 options 里 → 静默失配。
    """
    v = str(value or "").strip()
    opts = question.get("options") or {}
    if v in opts:
        return v
    for k, txt in opts.items():
        if str(txt) == v:
            return k
    return v


def bank_record(question: Dict[str, Any], answer: str, *, source: str = "") -> bool:
    """把「题目 + 正确答案」写进题库。**只允许传服务端确认过的答案。**

    ★ 每条记录**只存题目和答案**：`content` / `options` / `answer`。
      分值（`basePoints`）、来源（`source`）、`verified`、时间戳等**一概不落盘** ——
      这个文件是给人看、给脚本查的，不是日志。`source` 只用于控制台提示。
    """
    if not BANK_ENABLED:
        return False
    key = _opt_key(question, answer)
    qid = str(question.get("questionId") or "")
    if not qid or not key:
        return False
    bank_load()["questions"][qid] = {
        "content": question.get("content") or "",
        "options": dict(question.get("options") or {}),
        "answer": key,
    }
    if bank_save():
        print(f"        📚 已入库 {key}（{source or '?'}）"
              f" ← {os.path.basename(BANK_FILE)}")
    return True


def bank_stats() -> str:
    n = len(bank_load()["questions"])
    return f"{n} 道已确认答案｜{BANK_FILE}"


# ===== 每日任务：签到 / 浏览 / 领取 / 积分快照 / 凭证交叉确认 =====
def fresh_utrace() -> str:
    ms = int(time.time() * 1000)
    return (f"{ms}-{random.randint(1000000, 9999999)}-"
            f"{''.join(random.choices('0123456789abcdef', k=20))}-"
            f"{random.randint(10000000, 99999999)}")
def base_headers(account: Dict[str, str], *,
                 referer: str = "https://market.zhongan.com/") -> Dict[str, str]:
    utrace = fresh_utrace()
    h = {
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh-Hans;q=0.9",
        "Content-Type": "application/json;charset=UTF-8",
        "Origin": referer.rstrip("/"),
        "Referer": referer,
        "User-Agent": USER_AGENT,
        "t": "h5",
        "utrace": utrace,
        "traceid": utrace,
        "accessKey": account["access_key"],
    }
    if account.get("yd_token"):
        h["ydToken"] = account["yd_token"]
    return h
def api_json(sess: requests.Session, account: Dict[str, str], method: str,
             url: str, body: Optional[dict] = None) -> Dict[str, Any]:
    """调积分商城接口，校验 returnCode，返回完整响应体。"""
    resp = http(sess, method, url, headers=base_headers(account), json_body=body)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    try:
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"响应非 JSON：{resp.text[:120]}") from exc
    code = data.get("returnCode")
    if code == 401:
        raise RuntimeError("401 未登录：accessKey 已失效，请重新抓包更新")
    if code != 200:
        raise RuntimeError(f"{code} {data.get('returnMsg')}")
    return data
def do_signin(sess: requests.Session, account: Dict[str, str]) -> Dict[str, Any]:
    """进入会员页面 = 签到。返回 {'status': success|already|error, ...}。"""
    out: Dict[str, Any] = {"status": "error", "points": 0, "day": None,
                           "summary": "", "error": ""}
    data = api_json(sess, account, "POST", API_JOIN_MEMBER, {
        "openChannelCode": "ZADM",
        "autoReceiveMultiplierCard": True,
    })
    result = data.get("result") or {}

    if result.get("returnCode") == 40020:      # 黑名单兜底（正常走 api_json 会先抛）
        raise RuntimeError(f"账号受限：{result.get('returnMsg') or '黑名单'}")

    sign = result.get("checkSignInfo") or {}
    calendar = sign.get("checkSignInfoList") or []
    today_points = sign.get("todaySignInPoints")
    try:
        today_points = int(today_points or 0)
    except (TypeError, ValueError):
        today_points = 0

    # 已连续签到的天数 = 日历里 signStatus=1 的最大 signInDay
    signed_days = [int(i.get("signInDay") or 0) for i in calendar if i.get("signStatus")]
    out["day"] = max(signed_days) if signed_days else 0

    if today_points > 0:
        out["status"] = "success"
        out["points"] = today_points
        out["summary"] = f"签到成功 +{today_points} 分（连签第 {out['day']} 天）"
    elif sign.get("signInSuccess"):
        out["status"] = "success"
        out["summary"] = f"签到成功（连签第 {out['day']} 天，本次未返回具体分值）"
    else:
        out["status"] = "already"
        out["summary"] = (f"今日已签到（连签第 {out['day']} 天）"
                          if out["day"] else "今日已签到")
    return out
def fetch_tasks(sess: requests.Session, account: Dict[str, str]) -> List[Dict[str, Any]]:
    data = api_json(sess, account, "GET", API_TASKS)
    tasks = ((data.get("result") or {}).get("taskDetailInfoList")) or []
    return list(tasks)
def classify_task(task: Dict[str, Any]) -> str:
    """browse = 可脚本化的浏览任务；wework / app / other = 需人工。"""
    task_type = str(task.get("taskType") or "")
    url = str(task.get("taskUrl") or "")
    if task_type != "regularTask":
        return "other"
    if url.startswith(BROWSE_URL_PREFIX) and "bountyTaskId=" in url:
        return "browse"
    if "wework.zhongan.com" in url:
        return "wework"
    if url.startswith("zaapp://") or str(task.get("notAppRedirect") or ""):
        return "app"
    return "other"
def parse_task_query(task_url: str) -> Dict[str, str]:
    qs = urllib.parse.urlparse(task_url).query
    return {k: v[0] for k, v in urllib.parse.parse_qs(qs).items()}
def browse_init(sess: requests.Session, account: Dict[str, str],
                task_url: str, task_id: str, biz_origin: str) -> Dict[str, Any]:
    """GET browse/init → result（含服务端要求的停留秒数 value）。"""
    query = urllib.parse.urlencode({
        "taskId": task_id,
        "bizOrigin": biz_origin,
        "url": task_url,
        "techAccessKey": "",
    })
    url = f"{API_BOUNTY_TASK}/browse/init?{query}"
    headers = base_headers(account, referer="https://m.zhongan.com/")
    data = http(sess, "GET", url, headers=headers).json()
    if data.get("returnCode") != 200:
        raise RuntimeError(f"init 失败：{data.get('returnCode')} {data.get('returnMsg')}")
    return data.get("result") or {}
def browse_complete(sess: requests.Session, account: Dict[str, str],
                    task_url: str, task_id: str, biz_origin: str) -> Dict[str, Any]:
    """POST browse/complete → 上报完成。"""
    url = f"{API_BOUNTY_TASK}/browse/complete"
    headers = base_headers(account, referer="https://m.zhongan.com/")
    body = {"taskId": task_id, "bizOrigin": biz_origin,
            "url": task_url, "techAccessKey": ""}
    return http(sess, "POST", url, headers=headers, json_body=body).json()
def dwell_seconds(server_value: Any) -> float:
    """停留时长 = max(服务端要求 + 1, 配置区间随机值)。"""
    try:
        server = float(server_value or 0)
    except (TypeError, ValueError):
        server = 0.0
    return max(server + 1.0, random.uniform(DWELL_MIN, DWELL_MAX))
def do_browse(sess: requests.Session, account: Dict[str, str]) -> Dict[str, Any]:
    """跑浏览任务，返回汇总字典。"""
    out: Dict[str, Any] = {"browsed": [], "done_before": [], "manual": [],
                           "failed": [], "points": 0, "error": ""}
    try:
        tasks = fetch_tasks(sess, account)
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"拉取任务列表失败：{exc}"
        print(f"❌ {out['error']}")
        return out

    print(f"    任务列表共 {len(tasks)} 条")
    todo: List[Dict[str, Any]] = []
    for task in tasks:
        kind = classify_task(task)
        title = str(task.get("taskMainTitle") or task.get("taskCode") or "?")
        if kind == "browse":
            if task.get("taskStatus") == TASK_STATUS_DONE:
                out["done_before"].append(title)
            else:
                todo.append(task)
        elif kind == "wework":
            out["manual"].append(f"{title}（企业微信，需人工）")
        else:
            out["manual"].append(f"{title}（需 App 内打开，需人工）")

    if MAX_TASKS > 0:
        todo = todo[:MAX_TASKS]

    print(f"    今日已完成 {len(out['done_before'])} 条 / 待浏览 {len(todo)} 条 / "
          f"需人工 {len(out['manual'])} 条")
    if DRY_RUN:
        print("    ⚠️ DRY-RUN：只调用 init，不上报 complete")

    for idx, task in enumerate(todo, 1):
        title = str(task.get("taskMainTitle") or task.get("taskCode") or "?")
        task_url = str(task.get("taskUrl") or "")
        qs = parse_task_query(task_url)
        task_id = qs.get("bountyTaskId", "")
        biz_origin = qs.get("bizOrigin", "")
        award = task.get("awardPointValue")

        print(f"    [{idx}/{len(todo)}] {title}  (taskId={task_id}, +{award})")
        if not task_id or not biz_origin:
            print("        ⏭ 跳过：URL 缺少 bountyTaskId / bizOrigin")
            out["failed"].append(f"{title}（URL 参数缺失）")
            continue

        try:
            init_result = browse_init(sess, account, task_url, task_id, biz_origin)
        except Exception as exc:  # noqa: BLE001
            print(f"        ❌ init 失败：{exc}")
            out["failed"].append(f"{title}（init 失败）")
            continue

        server_value = init_result.get("value")
        wait = dwell_seconds(server_value)
        print(f"        · init OK，服务端要求 {server_value}s → 停留 {wait:.1f}s")
        time.sleep(wait)

        if DRY_RUN:
            print("        · DRY-RUN 结束，未上报 complete")
            out["browsed"].append(f"{title}（演练）")
            continue

        try:
            comp = browse_complete(sess, account, task_url, task_id, biz_origin)
        except Exception as exc:  # noqa: BLE001
            print(f"        ❌ complete 失败：{exc}")
            out["failed"].append(f"{title}（complete 异常）")
            continue

        if comp.get("returnCode") == 200:
            print(f"        ✅ complete 上报成功")
            out["browsed"].append(title)
            try:
                out["points"] += int(award or 0)
            except (TypeError, ValueError):
                pass
        else:
            print(f"        ❌ complete 被拒：{comp.get('returnCode')} {comp.get('returnMsg')}")
            out["failed"].append(f"{title}（{comp.get('returnMsg')}）")

        if GAP_MAX > 0:
            gap = random.uniform(GAP_MIN, GAP_MAX)
            print(f"        · 任务间隔 {gap:.1f}s")
            time.sleep(gap)

    if todo and not DRY_RUN:
        print("    复查浏览任务状态")
        try:
            after = fetch_tasks(sess, account)
        except Exception as exc:  # noqa: BLE001
            print(f"        ⚠️ 复查失败（不影响已上报结果）：{exc}")
            after = None
        if after is not None:
            for task in todo:
                title = str(task.get("taskMainTitle") or task.get("taskCode") or "?")
                cur = next((t for t in after if t.get("taskUrl") == task.get("taskUrl")), None)
                if cur is None or cur.get("taskStatus") == TASK_STATUS_DONE:
                    print(f"        ✅ {title}：已标记完成")
                else:
                    print(f"        ⚠️ {title}：状态仍为 {cur.get('taskStatus')}，未生效")
                    out["failed"].append(f"{title}（复查未见变化）")
    return out

def do_claim(sess: requests.Session, account: Dict[str, str]) -> Dict[str, Any]:
    """领取待领积分。

    ★★ 2026-10-06 真机实证（本轮踩的坑）：**不能**拿 `result.totalClaimedPoints` /
       `claimedCount` 判成败。那次服务端回 `result.code="SUCCESS"` 但这两个字段
       缺失，旧判据 `if claimed:` 直接判 fail，日志误报「领取返回空（SUCCESS）」。
       佐证：小程序 chunk `CoinMall/pages/Mgm` 的 handleGetPoint **一次都没读**
       这两个字段 —— 它 claim() 之后拿**本地** pendingPointList 求和当金额，
       再重拉 memberInfo 刷新总额。

    ⇒ 判据改成「以结果为准」，三层：
        ① 认 `code == "SUCCESS"`（大写比较，别再踩「code 非空即判失败」的老坑）；
        ② 领完**复查待领列表**：领取前有、领取后没了的，才是真被领走的；
        ③ 金额优先取服务端字段，缺失就用复查出的差值兜底。
    """
    out: Dict[str, Any] = {"status": "none", "count": 0, "points": 0,
                           "items": [], "summary": ""}
    data = api_json(sess, account, "GET", API_PENDING_LIST)
    pending = data.get("result") or []
    if isinstance(pending, dict):
        pending = pending.get("list") or []
    if not pending:
        out["summary"] = "无可领取积分"
        return out

    def _key(item: Dict[str, Any]) -> str:
        """待领条目的身份（复查配对用）：优先 taskCode，退回 taskName。"""
        return str(item.get("taskCode") or item.get("taskName")
                   or item.get("name") or "")

    def _pts(item: Dict[str, Any]) -> int:
        try:
            return int(item.get("pointsCount") or item.get("points") or 0)
        except (TypeError, ValueError):
            return 0

    out["items"] = [f"{_key(i)} +{_pts(i)}" for i in pending]
    print(f"    待领取 {len(pending)} 笔：{'、'.join(out['items'])}")

    if DRY_RUN:
        out["status"] = "dry"
        out["summary"] = f"可供领取 {sum(_pts(i) for i in pending)} 分（演练未领取）"
        return out

    # ★ body 对齐前端：前端 buildClaimBody 发的是 {utrace, openId}
    #   （openId 取自 zaMemberOpenid cookie）。我们原来发空 {}，服务端照样回
    #   200 / code=SUCCESS，但一笔都没领走 —— 怀疑就是少了 openId。
    hdr = base_headers(account)
    body: Dict[str, Any] = {"utrace": hdr.get("utrace") or fresh_utrace()}
    if account.get("open_id"):
        body["openId"] = account["open_id"]
    res = api_json(sess, account, "POST", API_CLAIM, body).get("result") or {}
    code = str(res.get("code") or "").strip().upper()
    try:
        srv_pts = int(res.get("totalClaimedPoints") or 0)
    except (TypeError, ValueError):
        srv_pts = 0
    cnt = res.get("claimedCount")

    # —— 复查：待领列表里「原来有、现在没了」的，就是真被领走的 ——
    left: Optional[List[Any]] = None
    try:
        d2 = api_json(sess, account, "GET", API_PENDING_LIST)
        left = d2.get("result") or []
        if isinstance(left, dict):
            left = left.get("list") or []
    except Exception as exc:  # noqa: BLE001
        print(f"    · 复查待领列表失败，改按服务端返回判定：{exc}")
    gone: List[Any] = []
    gone_pts = 0
    if left is not None:
        left_keys = {_key(i) for i in left}
        gone = [i for i in pending if _key(i) not in left_keys]
        gone_pts = sum(_pts(i) for i in gone)
    print(f"    · 服务端 code={code or '-'} claimedCount={cnt} "
          f"totalClaimedPoints={res.get('totalClaimedPoints')}；"
          f"复查待领 {'失败' if left is None else str(len(left)) + ' 笔'}")

    if gone:                                        # 复查证实条目被领走
        out["status"] = "success"
        out["count"] = int(cnt or len(gone))
        out["points"] = srv_pts or gone_pts
        out["summary"] = f"领取成功 {out['count']} 笔，+{out['points']} 分"
    elif left is None and code == "SUCCESS":        # 复查失败 → 退回服务端语义
        out["status"] = "success"
        out["count"] = int(cnt or len(pending))
        out["points"] = srv_pts or sum(_pts(i) for i in pending)
        out["summary"] = (f"领取成功 {out['count']} 笔，+{out['points']} 分"
                          "（复查未通过，按服务端 code=SUCCESS 判定）")
    else:
        out["status"] = "fail"
        out["summary"] = (f"领取未生效（待领仍 {len(left or [])} 笔，"
                          f"服务端 {code or res.get('message') or '未知'}）")
    return out

def fetch_snapshot(sess: requests.Session, account: Dict[str, str]) -> Dict[str, Any]:
    """积分快照。

    ⚠️ 凭证过期时 memberInfo 仍返回 returnCode=200，但 result 是「访客视图」
    （code=NOT_LOGIN / message=用户未登录 / isMember=false / 全 0）——必须靠 result.code 识别，
    否则会把未登录显示成「总 0」，比不显示更误导。

    ⚠️ 反向坑（2026-10-04 抓到真实成功响应才暴露）：登录成功时 result.code == "SUCCESS"，
    所以不能「code 非空即判失败」，否则凭证完全正常也会显示成「未取到（SUCCESS）」。

    ★★★ 字段语义（2026-10-06 实锤，**别再搞反**）
      memberInfo 只给三个数，名字有坑：
        totalPoints     —— 总积分 = 已生效 + 待生效
        effectingPoints —— 是「**待生效**」，不是「已生效」（-ing 指"生效中"）
        pendingPoints   —— 前端从不读它，实测恒 0，别拿它当「待生效」
      正确映射：已生效 = totalPoints − effectingPoints；待生效 = effectingPoints。
      证据：① 「积分明细」页 tabs 是 EFFECTIVE 已生效 / PENDING 待生效，该页自己算
              total = effectivePoints + pendingPoints；实测 queryPoints 回
              effectivePoints=280 / pendingPoints=3490，memberInfo 回
              totalPoints=3770 / effectingPoints=3490 / pendingPoints=0
              ⇒ effectingPoints ≡ queryPoints.pendingPoints（3490 完全相等）
            ② Home 顶部通知栏源码：已生效 = totalPoints − effectingPoints，
              待生效 = effectingPoints
            ③ 明细条目 pointsType="PENDING"/pointsTypeDesc="待生效"、
              isImmediateEffective=false、effectiveTime=2026-10-09 00:00:00（T+3 转入）
      取证：_probe/probe_points_semantics.py + _probe/points_semantics_20261006.log
    """
    data = api_json(sess, account, "GET", API_MEMBER_INFO)
    r = data.get("result") or {}
    biz_code = str(r.get("code") or "").strip()
    if biz_code and biz_code.upper() != "SUCCESS":     # NOT_LOGIN 等 → 未登录
        return {"ok": False, "reason": str(r.get("message") or biz_code)}

    def _num(v: Any) -> int:
        """服务端偶尔回字符串（openDays 就是 "8"）或 null，统一转 int。"""
        try:
            return int(float(v or 0))
        except (TypeError, ValueError):
            return 0

    total = _num(r.get("totalPoints"))
    pending = _num(r.get("effectingPoints"))     # ★ 待生效（名字有坑，见 docstring）
    return {
        "ok": True,
        "total": total,
        "effective": max(0, total - pending),    # ★ 已生效 = 总 − 待生效
        "pending": pending,                      # ★ 待生效 = effectingPoints
        "raw_total_field": r.get("totalPoints"),         # 原样留档，便于对账
        "raw_effecting_field": r.get("effectingPoints"),  # 原样留档
        "raw_pending_field": r.get("pendingPoints"),      # 前端不读，实测恒 0
        "days": r.get("openDays"),
        "nickname": r.get("nickname"),
    }

def check_credential(sess: requests.Session,
                     account: Dict[str, str]) -> Tuple[str, str]:
    """综合判定，返回 (state, detail)，state ∈ {alive, expired, unknown}。

    login/check 说"过期"时再用 memberInfo 交叉确认：两个独立接口都判死才认定过期，
    避免某天 login/check 改了鉴权要求导致整批账号被误跳过。
    """
    alive, detail = login_check(sess, account)
    if alive is True:
        return "alive", detail
    if alive is None:
        return "unknown", detail
    try:
        snap = fetch_snapshot(sess, account)        # 交叉确认（定义在下方）
    except Exception:  # noqa: BLE001
        snap = {}
    if snap.get("ok"):
        return "alive", "login/check 报 401，但 memberInfo 正常，按有效处理"
    return "expired", detail


# ===== 答题：healthquiz v2（home / AI 判题 / answer） =====

def quiz_headers(account: Dict[str, str]) -> Dict[str, str]:
    """答题页所需的整套小程序设备指纹 header（少关键项会 500 设备异常）。"""
    return {
        "content-type": "application/json",
        "accessKey": account["access_key"],
        "zaLoginCookieKey": account["access_key"],
        "ydToken": account.get("yd_token", ""),
        "openId": account.get("open_id", ""),
        "openIdToken": account.get("open_id_token", ""),
        "unionId": account.get("union_id", ""),
        "channel": account.get("channel", "1666"),
        "realChannelId": account.get("real_channel_id", "5"),
        "platform": "MINI_WECHAT",
        "isFincliP": "N",
        "t": "wechat_miniapp",
        "appCode": "",
        "Accept": "*/*",
        "Accept-Encoding": "gzip,compress,br,deflate",
        "User-Agent": USER_AGENT,
        "Referer": REFERER,
    }
def api_call(sess: requests.Session, account: Dict[str, str], method: str,
             url: str, body: Optional[dict] = None,
             params: Optional[dict] = None) -> Dict[str, Any]:
    """调 healthquiz 接口，把业务错误翻译成明确异常。"""
    resp = http(sess, method, url, headers=quiz_headers(account),
                json_body=body, params=params)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}：{resp.text[:120]}")
    try:
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"响应非 JSON：{resp.text[:120]}") from exc
    code = data.get("returnCode")
    if code == 401:
        raise RuntimeError("401 请登录：accessKey 已过期（≤2h），需重新登录小程序换新鲜凭证")
    if code == 500 and "设备异常" in str(data.get("returnMsg") or ""):
        raise RuntimeError(f"500 设备异常：缺少小程序设备指纹 header（{data.get('returnMsg')}）")
    if code == 104:
        raise RuntimeError("104 系统异常：body 字段不符合服务端 DTO（只发 activityCode/questionId/answer）")
    if code != 200:
        # ★ 把两个高频「其实有明确原因」的码翻译出来，省得再回头猜
        hint = {"500": "（多半是缺 ydToken/指纹头 → 判为非法请求）",
                "1020": "（交卷前必须先打 /answer/prepare）"}.get(str(code), "")
        raise RuntimeError(f"{code} {data.get('returnMsg')}{hint}")
    return data
def fetch_home(sess: requests.Session, account: Dict[str, str]) -> Dict[str, Any]:
    data = api_call(sess, account, "GET", API_QUIZ_HOME, params={"activityCode": ACTIVITY_CODE})
    return data.get("result") or {}
def extract_questions(home: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把 home 响应里的题目规整成 [{questionId, qaNo, content, options:{A:..}, ...}]。"""
    tq = home.get("todayQuestions") or {}
    out: List[Dict[str, Any]] = []
    for q in (tq.get("questions") or []):
        options = {}
        for key in OPTION_KEYS:
            val = q.get(f"option{key}")
            if val not in (None, ""):
                options[key] = str(val)
        out.append({
            "questionId": q.get("questionId"),
            "qaNo": q.get("qaNo"),
            "content": str(q.get("content") or ""),
            "questionType": q.get("questionType"),
            "options": options,
            "basePoints": q.get("basePoints"),
            "wrongPoints": q.get("wrongPoints"),
            "correctCount": q.get("correctCount"),
            "wrongCount": q.get("wrongCount"),
        })
    return out
def answer_value(question: Dict[str, Any], key: str) -> str:
    """按配置决定交给服务端的是选项字母还是选项原文。"""
    if ANSWER_STYLE == "text":
        return question["options"].get(key, key)
    return key

def ai_max_tokens_for(model: str) -> int:
    """★ 2026-10-07：按模型取 max_tokens（推理型模型需要更大的思维链预算）。

    优先 QUIZ_AI_MAX_TOKENS（显式设置则对所有模型一视同仁），否则查
    CONFIG_AI_MAX_TOKENS_BY_MODEL，最后回落到全局默认 CONFIG_AI_MAX_TOKENS。
    """
    if AI_MAX_TOKENS is not None:
        return AI_MAX_TOKENS
    return int(CONFIG_AI_MAX_TOKENS_BY_MODEL.get(model, CONFIG_AI_MAX_TOKENS))


def _ask_one_model(model: str, max_tokens: int, prompt: str,
                   question: Dict[str, Any]) -> Tuple[Optional[str], str, str]:
    """问**单个模型一次**。返回 (字母|None, 详细说明, 简短原因)。

    ★ 两个说明的分工（2026-10-07 定）：**详细说明**只进控制台日志（含 HTTP 状态码 /
      响应体片段 / finish_reason / 服务端实际 model）；**简短原因**会被 ai_pick 拼进
      `needs`，也就是**推送**里那一行 —— 必须短，绝对不能把响应体塞进去。

    ★ 2026-10-07：这里 **retries=0**，不重试 —— 重试交给外面的「候选模型链」。
      同一个模型连撞 3 次读超时纯属浪费（面板到 api.hcnsec.cn 约 1/3 概率卡满 AI_TIMEOUT）。
    ★ 同日修：以前把 resp.json() 与取 content 全裹在一个 try 里，HTTP 状态码和响应体
      被整个吞掉，日志只剩 `Expecting value: line 1 column 1 (char 0)`，排障全靠外部探针。
      现在把「状态码 + 响应体片段 + finish_reason + 服务端实际 model」都带出来。
    """
    body = {
        "model": model,
        "messages": [
            {"role": "system",
             "content": "你是严谨的中文答题助手，只输出一个选项字母，不要解释。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        # ★ 推理型模型（Qwen3.8 / sensenova-6.8 / glm-5.3 等）会先输出一轮思维链：
        #   max_tokens 太小（如 8）会被 reasoning 全吃掉 → finish_reason=length、
        #   连 `content` 键都不返回（HTTP 仍是 200，极易被误判成「模型不给答案」）。
        #   实测：Qwen3.8 reasoning≈270（1024 够）；sensenova-6.8 reasoning≈1082
        #   （1024 不够，必须 ≥2048）。可用 QUIZ_AI_MAX_TOKENS 全局覆盖。
        "max_tokens": max_tokens,
    }
    try:
        resp = http(new_session(), "POST", f"{AI_BASE_URL}/chat/completions",
                    headers={"Authorization": f"Bearer {AI_API_KEY}",
                             "Content-Type": "application/json"},
                    json_body=body, timeout=AI_TIMEOUT, retries=0)
    except Exception as exc:  # noqa: BLE001
        return None, f"[{model}] 请求失败（{AI_TIMEOUT}s 内未拿到响应）：{exc}", "超时/网络错"

    snippet = " ".join((resp.text or "").split())[:120]
    if resp.status_code != 200:
        return None, f"[{model}] HTTP {resp.status_code}：{snippet!r}", f"HTTP {resp.status_code}"
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return None, f"[{model}] HTTP {resp.status_code} 但响应不是 JSON：{snippet!r}", "响应非 JSON"

    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    text = str(msg.get("content") or "")
    if not text.strip():
        fr = choice.get("finish_reason")
        real = data.get("model")
        if fr == "length":
            why = (f"[{model}] 输出被截断（finish_reason=length，"
                   f"max_tokens={max_tokens} 被 reasoning 吃满）"
                   f"——请调大 QUIZ_AI_MAX_TOKENS")
            return None, why, "预算被思维链吃满(截断)"
        why = f"[{model}] 返回空内容（finish_reason={fr}，服务端实际 model={real}）"
        return None, why, "返回空内容"

    up = str(text).strip().upper()
    for ch in up:
        if ch in OPTION_KEYS and ch in question["options"]:
            return ch, f"[{model}] 答 {ch}（原文：{text.strip()[:40]}）", ""
    return None, f"[{model}] 未给出有效选项：{text.strip()[:60]}", "未给出有效选项"


def _race_pick(question: Dict[str, Any], prompt: str,
               models: List[str]) -> Tuple[Optional[Tuple[float, str, str, str]],
                                           List[str], Dict[str, float]]:
    """★ 答题前测速：把**这道真题**同时发给所有候选模型，谁先给出有效选项谁胜出。

    返回 (胜出者|None, 失败简述, {模型: 耗时})，胜出者 = (耗时, 模型, 字母, 说明)。

    ★ 为什么不用「ping 一下」测速（2026-10-23 实测教训，反例很硬）：
      同一批模型，短 prompt + max_tokens=64 探出来的耗时与真实答题**完全不成比例** ——
      DeepSeek-V4-Pro 探活 2.2s，真答一道题要 38.3s（逐 token 极慢）；
      而 auto / sensenova 只有 4s。用 ping 排序会**把最慢的选成最快**，越"优化"越慢。
      ⇒ 测速必须用真实题目 + 真实 max_tokens，否则结论是反的。
    ★ 为什么并发赛马、而不是串行测完再答：
      串行得等最慢那个（38s）才能确定谁最快，纯白等；赛马拿到第一个有效答案就返回，
      耗时 ≈ 最快模型。而且胜出者给出的答案**直接复用**为本题答案 ——
      这次并发不是额外开销，它本身就是第一题的作答。
    ★ 其余模型在 daemon 线程里继续跑，不 join、不等待（进程退出即回收）。
    """
    import queue
    import threading

    q: "queue.Queue[Tuple[float, str, Optional[str], str, str]]" = queue.Queue()

    def worker(model: str) -> None:
        t0 = time.time()
        try:
            key, why, brief = _ask_one_model(model, ai_max_tokens_for(model), prompt, question)
        except Exception as exc:  # noqa: BLE001
            key, why, brief = None, f"[{model}] 异常：{exc}", "异常"
        q.put((time.time() - t0, model, key, why, brief))

    for m in models:
        threading.Thread(target=worker, args=(m,), daemon=True).start()

    fails: List[str] = []
    costs: Dict[str, float] = {}
    winner: Optional[Tuple[float, str, str, str]] = None
    got = 0
    while got < len(models):
        try:
            dt, model, key, why, brief = q.get(timeout=AI_TIMEOUT + 5)
        except queue.Empty:
            break
        got += 1
        costs[model] = dt
        if key:
            winner = (dt, model, key, why)
            print(f"        ⏱ {model} 先给出答案（{dt:.1f}s）")
            break
        fails.append(f"{model} {brief}")
        print(f"        ↻ 测速试答 {model} 未给出答案：{why}")
    return winner, fails, costs


def _ordered_models() -> List[str]:
    """本次提问顺序：[测速胜出的模型] + 其余按配置顺序（其余只当兜底）。"""
    if _AI_FAST_MODEL and _AI_FAST_MODEL in AI_MODELS:
        return [_AI_FAST_MODEL] + [m for m in AI_MODELS if m != _AI_FAST_MODEL]
    return list(AI_MODELS) or [CONFIG_AI_MODEL]


def ai_pick(question: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """让大模型选一个选项字母。返回 (字母|None, 说明)。

    ★ 2026-10-23：**答题前先测速**。第一次需要 AI 判题时，把这道题并发发给所有
      候选模型，谁先给出有效选项就用谁（它的答案直接作为本题答案）；之后所有题
      都优先用这个「实测最快」的模型（_ordered_models）。
      QUIZ_AI_PROBE=0 可关掉，退回「纯按 CONFIG_AI_MODEL 顺序串行试」。
    ★ 说明（这句会进推送）保持短；每个模型的详细失败原因只打控制台。
    ★ 答错不亏：do_quiz 会拿服务端回的 correctOption 入库，下一轮此题必命中。
    """
    global _AI_FAST_MODEL
    if not AI_API_KEY or not AI_BASE_URL:
        return None, "AI 判题未配置：代码里的 CONFIG_AI_BASE_URL / CONFIG_AI_API_KEY 为空"

    lines = [f"题目：{question['content']}", ""]
    for key in OPTION_KEYS:
        if key in question["options"]:
            lines.append(f"{key}. {question['options'][key]}")
    prompt = "\n".join(lines) + "\n\n请判断正确答案，只输出选项字母（如 A），不要任何其他文字。"

    # ① 还没测过速 → 赛马：并发问所有候选，第一个给出有效答案的胜出
    if AI_PROBE_ENABLED and _AI_FAST_MODEL is None and len(AI_MODELS) > 1:
        winner, fails, costs = _race_pick(question, prompt, AI_MODELS)
        if winner:
            dt, model, key, why = winner
            _AI_FAST_MODEL = model
            print(f"     ⇒ 本次答题用 {model}（答题前测速：{len(AI_MODELS)} 个模型并发，"
                  f"它最快 {dt:.1f}s，其余仅作兜底）")
            return key, f"{why}（答题前测速最快：{dt:.1f}s / {len(AI_MODELS)} 个候选）"
        print("     ⚠️ 测速阶段无人给出答案 → 回退为按顺序逐个试")

    # ② 常规：按 [最快模型] + 配置顺序 逐个试（每个只问一次）
    models = _ordered_models()
    briefs: List[str] = []
    for i, model in enumerate(models):
        key, why, brief = _ask_one_model(model, ai_max_tokens_for(model), prompt, question)
        if key:
            if i > 0:
                why += f"（第 {i + 1} 个候选模型兜底，前 {i} 个未给出答案）"
            return key, why
        briefs.append(f"{model} {brief}")
        print(f"        ↻ 判题 {model} 未给出答案：{why}")
    # ★ 推送那行必须短：模型越多，「逐条列原因」越长（5 个就能超 120 字灌爆推送）。
    #   ⇒ 按原因归类计数、只留前 2 类；每个模型的明细早已逐条打到控制台。
    tally: Dict[str, int] = {}
    for _b in briefs:
        _r = _b.split(" ", 1)[1] if " " in _b else _b
        tally[_r] = tally.get(_r, 0) + 1
    _detail = "、".join(f"{k}×{n}" if n > 1 else k
                        for k, n in sorted(tally.items(), key=lambda kv: -kv[1])[:2])
    return None, f"AI 判题失败（{len(models)} 个候选都不给答案）：{_detail}"

def submit_answer(sess: requests.Session, account: Dict[str, str],
                  question_id: Any, value: str) -> Dict[str, Any]:
    # ★ 必须先 prepare：源码里小程序用 `preparedQuestionIds` 去重，每题交卷前先打
    #   /answer/prepare；不prepare 服务端回 1020「请重新进入答题页」。
    try:
        api_call(sess, account, "POST", API_QUIZ_PREPARE,
                 body={"activityCode": ACTIVITY_CODE, "questionId": question_id})
    except Exception:  # noqa: BLE001
        pass          # prepare 失败不阻断：真正判定以 answer 的返回为准
    body = {"activityCode": ACTIVITY_CODE, "questionId": question_id, "answer": value}
    data = api_call(sess, account, "POST", API_QUIZ_ANSWER, body=body,
                    params={"activityCode": ACTIVITY_CODE})
    return data.get("result") or {}
def parse_result(res: Dict[str, Any]) -> Dict[str, Any]:
    """交卷响应结构未知，做兼容解析（不同字段名都试一遍）。"""
    def first(*keys: str) -> Any:
        for k in keys:
            if isinstance(res, dict) and res.get(k) is not None:
                return res[k]
        return None
    return {
        "isCorrect": first("isCorrect", "correct", "right"),
        "correctOption": first("correctOption", "rightOption", "rightAnswer", "answer"),
        "analysis": first("analysis", "explanation"),
        "points": first("points", "awardPoints", "basePoints", "gainPoints"),
        "raw": res,
    }

def do_quiz(sess: requests.Session, account: Dict[str, str],
            preset: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"status": "error", "questions": [], "answered": [],
                           "points": 0, "summary": "", "needs": [], "error": "",
                           "auth_error": "", "raw_home": {}}
    try:
        home = fetch_home(sess, account)
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
        out["summary"] = f"取题失败：{exc}"
        print(f"    ❌ {out['summary']}")
        return out

    out["raw_home"] = home
    if not home.get("activityActive"):
        out["status"] = "inactive"
        out["summary"] = ("活动当前不可参与（activityActive=false）——"
                          "可能是未登录/活动未开始/今日已结束")
        return out

    questions = extract_questions(home)
    out["questions"] = questions

    if home.get("todayAnswered"):
        out["status"] = "already"
        out["summary"] = "今日已答过（todayAnswered=true）"
        return out
    if not questions:
        out["status"] = "noq"
        out["summary"] = "服务端未下发题目（todayQuestions 为空）"
        return out

    print(f"   今日 {len(questions)} 题，总题分 {home.get('totalQuestionPoints')}，"
          f"剩余可得 {home.get('remainingPoints')}")

    if FETCH_ONLY:
        out["status"] = "fetched"
        out["summary"] = f"已取题 {len(questions)} 道（--fetch-only，未交卷）"
        return out

    for q in questions:
        qid = q["questionId"]
        qno = q.get("qaNo")
        print(f"   [第{qno}题] {q['content'][:40]}  "
              f"选项 {list(q['options'].keys())}  +{q['basePoints']}")

        key: Optional[str] = None
        how = ""
        if preset is not None and str(qid) in preset:
            key = str(preset[str(qid)]).strip().upper()
            how = "预设答案"
        # ★ 本地题库优先：命中就直接用，不再调 AI（题库只收服务端确认过的答案）
        banked = bank_lookup(qid, q["options"])
        if banked:
            key, how = banked, "题库命中"
        if key is None or key not in q["options"]:
            key, how = ai_pick(q)

        if key is None:
            print(f"        ⚠️ 判题未定：{how}")
            out["needs"].append(f"第{qno}题（{how}）")
            continue

        value = answer_value(q, key)
        print(f"        · {how} → 提交 answer={value!r}")
        if DRY_RUN:
            out["answered"].append(f"第{qno}题→{key}（演练未提交）")
            continue

        try:
            res = submit_answer(sess, account, qid, value)
        except Exception as exc:  # noqa: BLE001
            print(f"        ❌ 交卷失败：{exc}")
            if "401" in str(exc):
                out["auth_error"] = str(exc)
            out["needs"].append(f"第{qno}题（交卷失败：{exc}）")
            continue

        pr = parse_result(res)
        verdict = pr["isCorrect"]
        if verdict is True:
            print(f"        ✅ 答对，+{pr['points']}")
            bank_record(q, key, source=how)          # ★ 答对 → 入库
            out["answered"].append(f"第{qno}题 {key} ✅ +{pr['points']}")
            try:
                out["points"] += int(pr["points"] or 0)
            except (TypeError, ValueError):
                pass
        elif verdict is False:
            right = pr["correctOption"]
            print(f"        ❌ 答错（正确答案 {right}）")
            # ★ 服务端直接告知正确答案 = 最高可信度，立即入库（下次必命中）
            if right:
                bank_record(q, str(right), source="服务端告知")
            out["answered"].append(f"第{qno}题 {key} ❌（正确答案 {right}）")
            if RETRY_ON_WRONG and right:
                try:
                    res2 = submit_answer(sess, account, qid, str(right))
                    pr2 = parse_result(res2)
                    if pr2["isCorrect"]:
                        print(f"        ✅ 改答 {right} 命中，+{pr2['points']}")
                        out["answered"][-1] += f" → 改答 {right} ✅"
                        try:
                            out["points"] += int(pr2["points"] or 0)
                        except (TypeError, ValueError):
                            pass
                except Exception as exc:  # noqa: BLE001
                    print(f"        ⚠️ 改答失败：{exc}")
        else:
            print(f"        ⏳ 交卷已受理（响应未含判定字段）：{json.dumps(res, ensure_ascii=False)[:120]}")
            out["answered"].append(f"第{qno}题 {key}（已提交）")
        time.sleep(random.uniform(1.5, 3.5))

    if out.get("auth_error") and not out["answered"]:
        out["status"] = "error"
        out["error"] = out["auth_error"]
        out["summary"] = "accessKey 已过期（401 请登录），无法交卷——需重新登录小程序换取新鲜凭证"
    elif not DRY_RUN and out["answered"]:
        try:
            after = fetch_home(sess, account)
            if after.get("todayAnswered"):
                out["status"] = "success"
                out["summary"] = f"今日答题完成，本次 +{out['points']} 分"
            else:
                out["status"] = "partial"
                out["summary"] = ("已提交但复查 todayAnswered 仍为 false，"
                                  "可能只答了部分题目")
        except Exception as exc:  # noqa: BLE001
            out["status"] = "submitted"
            out["summary"] = f"已提交（复查失败：{exc}）"
    elif DRY_RUN:
        out["status"] = "dry"
        out["summary"] = f"演练：{len(out['answered'])}/{len(questions)} 题已判定，未提交"
    else:
        out["status"] = "partial"
        out["summary"] = "未提交任何答案"
    return out
def _mall_headers(account: Dict[str, str]) -> Dict[str, str]:
    """积分商城（appapi 域）header：沿用小程序设备指纹，另加 H5 标识。"""
    h = dict(quiz_headers(account))
    h["t"] = "h5"
    return h

def fetch_points(sess: requests.Session, account: Dict[str, str]) -> Dict[str, Any]:
    """取积分快照。始终返回 dict：成功 {"ok": True, total/effective/pending...}，
    失败 {"ok": False, "reason": ...}（绝不影响主流程）。

    ⚠️ 凭证过期时 memberInfo 仍返回 returnCode=200，但 result 是「访客视图」
    （code=NOT_LOGIN / message=用户未登录 / isMember=false / 全 0），必须靠 result.code 识别，
    否则会显示假的「总 0」。

    ⚠️ 反过来也有坑（2026-10-04 抓到真实成功响应才暴露）：登录成功时 result.code == "SUCCESS"，
    所以不能「code 非空即判失败」，否则凭证完全正常也会被显示成「未取到（SUCCESS）」。

    ★★ 字段语义（2026-10-06 实锤，**别再搞反**）：memberInfo 只回三个数，名字有坑 ——
        totalPoints     = 总积分 = 已生效 + 待生效
        effectingPoints = **待生效**（不是「已生效」；-ing 指"生效中"）
        pendingPoints   = 前端从不读，实测恒 0 —— 别拿它当「待生效」
      ⇒ 已生效 = totalPoints − effectingPoints；待生效 = effectingPoints。
      证据：① 「积分明细」页 tabs 是 EFFECTIVE 已生效 / PENDING 待生效，该页自己算
            total = effectivePoints + pendingPoints；实测 queryPoints 回
            effectivePoints=280 / pendingPoints=3490，而 memberInfo 回
            totalPoints=3770 / effectingPoints=3490 / pendingPoints=0（3490 完全对上）；
            ② Home 顶部通知栏：已生效 = totalPoints − effectingPoints；
            ③ 明细条目 pointsType="PENDING"/pointsTypeDesc="待生效"，T+3 才转入生效余额。
      取证：_probe/probe_points_semantics.py + _probe/points_semantics_20261006.log
    """
    def _num(v: Any) -> int:
        """服务端偶尔回字符串（openDays 就是 "8"）或 null，统一转 int。"""
        try:
            return int(float(v or 0))
        except (TypeError, ValueError):
            return 0

    reason = "接口异常"
    for hdr in (_mall_headers(account), quiz_headers(account)):
        try:
            resp = http(sess, "GET", API_MEMBER_INFO, headers=hdr, retries=1)
        except Exception:  # noqa: BLE001
            reason = "请求失败"
            continue
        if resp.status_code != 200:
            reason = f"HTTP {resp.status_code}"
            continue
        try:
            data = resp.json()
        except Exception:  # noqa: BLE001
            reason = "响应非 JSON"
            continue
        if data.get("returnCode") != 200:
            reason = str(data.get("returnMsg") or data.get("returnCode"))
            continue
        r = data.get("result") or {}
        if not r:
            reason = "返回空"
            continue
        # 成功时 code == "SUCCESS"（真实抓包确认）；只有「非 SUCCESS 的非空 code」才是未登录/异常
        biz_code = str(r.get("code") or "").strip()
        if biz_code and biz_code.upper() != "SUCCESS":
            reason = str(r.get("message") or biz_code)
            continue
        return {
            "ok": True,
            "total": _num(r.get("totalPoints")),
            # ★ 2026-10-06 实锤：effectingPoints 是「待生效」不是「已生效」；
            #   已生效 = 总 − 待生效；memberInfo 的 pendingPoints 前端从不读（真机恒 0）。
            "effective": max(0, _num(r.get("totalPoints")) - _num(r.get("effectingPoints"))),
            "pending": _num(r.get("effectingPoints")),
            "days": r.get("openDays"),
            "nickname": r.get("nickname"),
        }
    return {"ok": False, "reason": reason}

def format_points(before: Dict[str, Any], after: Dict[str, Any]) -> str:
    """把积分快照格式化成一行文案（当前积分 + 本次变化）。"""
    if not after or not after.get("ok"):
        return f"💰 积分：未取到（{(after or {}).get('reason') or '未知'}）"
    total = after.get("total")
    eff = after.get("effective")
    pend = after.get("pending")
    line = f"💰 积分：总 {total}"
    if eff is not None or pend is not None:
        line += f"（已生效 {eff} / 待生效 {pend}）"
        if pend:
            line += "　待生效 T+3 转入"
    nick = str(after.get("nickname") or "").strip()
    if nick:
        line += f"　{nick}"
    try:
        b = before or {}
        if b.get("ok") and total is not None and b.get("total") is not None:
            delta = int(total) - int(b["total"])
            if delta:
                line += f"　本次 {'+' if delta > 0 else ''}{delta}"
    except (TypeError, ValueError):
        pass
    return line


# ===== 编排：凭证兜底 → 每日任务 → 答题 → 汇总 =====


def yyb_quiet_authorize(sess: requests.Session,
                        account: Dict[str, str]) -> Tuple[Dict[str, str], str]:
    """用新的 wx.login code 换「小程序会话指纹」：encOpenId / encUnionId / openIdToken。

    源码依据：vendors.js:2441-2452 → POST /appapi/dm-account/miniapp/quietauthorize
              （s1.UL = form-urlencoded），body {code, channel, url, bizOrigin,
              encryptKey, bindKey, extraInfo}
    ★ 实测（2026-10-04）：只发 {code, channel} 就够，返回的
      encOpenId / encUnionId 与用户抓包的 openId / unionId **逐字节一致**。
      不补这三项 → healthquiz/v2/home 恒回 500「设备异常，请重试」。
    """
    if not YYB_BASE or not acc_ref(account):
        return {}, "global_config.json 缺 middle_platform 或该账号没有 openid（YYB ref），无法补指纹"
    code, why = yyb_get_code(sess, acc_ref(account))
    if not code:
        return {}, f"YYB 取 code 失败：{why}"
    form = {"code": code, "channel": account.get("channel") or ZADM_CHANNEL}
    try:
        resp = http(sess, "POST", API_QUIET_AUTHORIZE,
                    headers=_login_by_phone_headers(account), form_body=form, retries=0)
    except Exception as exc:  # noqa: BLE001
        return {}, f"quietauthorize 请求失败：{exc}"
    if resp.status_code != 200:
        return {}, f"quietauthorize HTTP {resp.status_code}：{resp.text[:120]}"
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        return {}, f"quietauthorize 响应非 JSON：{resp.text[:120]}"
    val = body.get("value") if isinstance(body.get("value"), dict) else {}
    if not body.get("isSuccess") or not val.get("encOpenId"):
        return {}, f"quietauthorize 拒绝：{body.get('message') or body.get('code') or body}"
    return {
        "open_id": str(val.get("encOpenId") or ""),
        "union_id": str(val.get("encUnionId") or ""),
        "open_id_token": str(val.get("openIdToken") or ""),
    }, "指纹已补齐（openId / unionId / openIdToken）"


def mint_yd_token(sess: requests.Session) -> str:
    """向易盾设备指纹服务「铸」一把新的 ydToken —— ★ **不再需要手机抓包**。

    源码依据（vendors.js 模块 53566 = `Fingerprint-wx-2.0.8.js`）：
      · `CONFIG.appId` / `apiServer` / `timeout`（vendors.js:6512）
      · `POST {apiServer}/v4/apl/up`，body = `{p:appId, v:sdkVersion,
        vk:versionKey, n:<nonce>, d:<设备采集数据>}`（vendors.js:5898）
      · 响应 `data.dt` 即小程序写进 storage `za_wechat_miniapp_fpToken` 的
        `{t:"wechat_miniapp", ydToken}` 里的那个值（`m1 = (h1 = n1.v).dt`）

    实测（2026-10-05）：
      · `d` 传空串服务端照样签发（SDK 那套设备采集可以不实现）
      · 签发的 token 通过 `claimPendingPoints`(rc=200) 与 `answer/prepare`(1003)
      · 同一把可重复使用；每次签发的值互不相同
    """
    body = {
        "p": FP_APP_ID,
        "v": FP_SDK_VERSION,
        "vk": FP_VERSION_KEY,
        "n": str(int(time.time() * 1000) % 1000000),
        "d": "",
    }
    try:
        resp = sess.post(FP_UPLOAD_URL, json=body, timeout=FP_TIMEOUT)
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"易盾指纹服务不可达（{FP_UPLOAD_URL}）：{exc}") from exc
    if data.get("code") != 200:
        raise RuntimeError(f"易盾签发失败：code={data.get('code')} "
                           f"msg={data.get('msg')}")
    token = str((data.get("data") or {}).get("dt") or "").strip()
    if not token:
        raise RuntimeError("易盾响应里没有 data.dt："
                           + json.dumps(data, ensure_ascii=False)[:160])
    return token


def ensure_fingerprint(sess: requests.Session, account: Dict[str, str],
                       force: bool = False) -> Tuple[bool, str]:
    """确保答题/领取所需的指纹字段齐备。

    ★ `ydToken` 由 `mint_yd_token()` **自动签发**（易盾指纹服务），无需手机抓包；
      **默认每次运行都重铸一把**（`FP_MINT_EVERY_RUN`）—— token 有 TTL，旧值会 500；
      `force=True` 则无条件换新（服务端判「500 非法请求」时的自愈路径）。
    基础指纹（openId / unionId / openIdToken）仍走 YYB 的 quietauthorize。
    """
    notes: List[str] = []
    # ★ 为什么默认每次都要重铸：ydToken 有服务端 TTL，**过期后** `joinMember`（签到）
    #   与 `claimPendingPoints`（领取）会回 500「非法请求」。而「有 token 就不换」在
    #   token 过期时会**永久卡死** —— 它只在**完全缺 token** 时才补，永远等不到自愈。
    #   2026-10-05 实证：同一个 joinMember 请求，仅把 ydToken 从旧值换成本次新铸的值，
    #   返回就从 500「非法请求」变成 200（带回 accountId + checkSignInfo）。
    #   重铸成本 = 1 个 HTTP 请求；要旧行为设 ZHONGAN_FP_MINT_EVERY_RUN=0。
    if FP_AUTO_MINT and (force or FP_MINT_EVERY_RUN or not account.get("yd_token")):
        had_token = bool(account.get("yd_token"))
        try:
            tok = mint_yd_token(sess)
            if tok != account.get("yd_token"):
                account["yd_token"] = tok
                notes.append("ydToken 已" + ("换新" if (force or had_token) else "自动补发")
                             + f"（易盾 {tok[:8]}…）")
            sync_fingerprint_to_global(account)   # 立刻回写，便于人工核对/跨机复用
        except Exception as exc:  # noqa: BLE001
            notes.append(f"⚠️ ydToken 自动补发失败：{exc}")

    has_basic = bool(account.get("open_id") and account.get("open_id_token"))
    if not force and has_basic:
        sync_fingerprint_to_global(account)
        return True, "；".join(notes + ["指纹已在缓存中"])

    fields, why = yyb_quiet_authorize(sess, account)
    if fields:
        account.update(fields)
        sync_fingerprint_to_global(account)      # 新指纹立刻回写，便于人工核对/跨机复用
        return True, "；".join(notes + [why])
    if force and has_basic and account.get("yd_token"):
        # 强制刷新时：ydToken 已换新、基础指纹本来就在 → 不必因 YYB 失败而整体失败
        sync_fingerprint_to_global(account)
        return True, "；".join(notes + [f"{why}（沿用已有 openId 指纹）"])
    return False, "；".join(notes + [why])


def ensure_credential(sess: requests.Session, account: Dict[str, str],
                      want_quiz: bool = False) -> Tuple[str, str, str]:
    """把凭证弄到"能用"。返回 (state, detail, source)。

    state ∈ {alive, expired, unknown}；source ∈ {'', refresh, login}。
    拿到新 key / 补到指纹都会就地更新 account 并写回凭证缓存。
    """
    state, detail = check_credential(sess, account)
    src = ""

    # (a) 有效 → 顺手续期（延长有效期；服务端可能回"没有返回信息"= key 不变）
    if state == "alive":
        if REFRESH_ON_ALIVE:
            nk, why = refresh_access_key(sess, account)
            if nk and nk != account.get("access_key"):
                account["access_key"] = nk
                ok2, d2 = login_check(sess, account)
                if ok2:
                    src = "refresh"
                    detail = f"{detail}；续期已换新 key"
                else:
                    return "unknown", f"{detail}；续期拿到新 key 但复验失败（{d2}）", ""
            elif nk:
                src = "refresh"
                detail = f"{detail}；{why}"
            else:
                detail = f"{detail}；续期未成功（{why}）"

    # (b) 过期 → 自动换证
    elif state == "expired":
        if not AUTO_LOGIN:
            return "expired", detail, ""
        ok, new_key, why = try_auto_login(sess, account)
        if not ok:
            return "expired", f"{detail}；自动换证失败：{why}", ""
        account["access_key"] = new_key
        ok2, d2 = login_check(sess, account)
        if not ok2:
            return "unknown", f"{why}，但复验失败：{d2}", ""
        src = "login"
        state = "alive"          # ★ 换证成功，必须改回 alive，否则后续仍按过期跳过
        detail = f"凭证已过期 → {why}（复验有效）"

    # (c) 答题需要小程序会话指纹：缺就补（换证后必缺）
    if want_quiz and state != "expired" and account.get("access_key"):
        _ok_fp, why_fp = ensure_fingerprint(sess, account)
        detail = f"{detail}；指纹：{why_fp}"

    if src or (want_quiz and account.get("open_id_token")):
        _persist(account, src or "alive")
    return state, detail, src


def _persist(account: Dict[str, str], source: str) -> None:
    """把账号写回凭证缓存（dry-run 时只打印）。"""
    if DRY_RUN:
        print("    🧪 [dry-run] 不写凭证缓存")
        return
    try:
        data = {"accounts": []}
        with open(CRED_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data.get("accounts"), list):
            data["accounts"] = []
    except Exception:  # noqa: BLE001
        data = {"accounts": []}
    upsert_cache(data, account, source)
    save_cache(data)


def run_account(account: Dict[str, str]) -> Dict[str, Any]:
    res: Dict[str, Any] = {"account": account["name"], "errors": [],
                           "signin": None, "browse": None, "claim": None,
                           "snapshot": {}, "quiz": None, "points_line": "",
                           "cred": {}, "expired": False}
    sess = new_session()

    print(f"\n{'=' * 62}")
    print(f"账号：{account['name']}  accessKey={mask(account['access_key'])}")
    print(f"{'=' * 62}")

    # [0] 凭证兜底（探活 → 续期 → 换证 → 补指纹）
    print("[0] 凭证兜底")
    state, detail, source = ensure_credential(sess, account, want_quiz=ENABLE_QUIZ)
    res["cred"] = {"state": state, "detail": detail, "source": source}
    icon = {"alive": "✅", "expired": "⛔", "unknown": "⚠️"}.get(state, "⚠️")
    print(f"    {icon} {detail}")
    if account.get("access_key"):
        print(f"    · 生效 accessKey={mask(account['access_key'])}"
              + (f"（来源 {source}）" if source else ""))
    if state == "expired":
        msg = f"{detail}，已跳过全部积分任务"
        res["expired"] = True
        res["errors"].append(msg)
        res["snapshot"] = {"ok": False, "reason": "accessKey 已过期"}
        res["points_line"] = "💰 积分：未取到（accessKey 已过期）"
        return res

    if ENABLE_SIGNIN:
        print("[1] 每日签到（进入会员页面）")
        signin_exc: Optional[Exception] = None
        try:
            res["signin"] = do_signin(sess, account)
        except Exception as exc:  # noqa: BLE001
            signin_exc = exc
            # ★ 自愈：ydToken 失效时 `joinMember` 回 500「非法请求」→ 强铸一把新的重试一次。
            #   （默认每次运行已会重铸，这里是「运行中途 token 失效」的兜底。）
            if "500" in str(exc) and FP_AUTO_MINT:
                print(f"    🔄 签到返回 {exc} → 重新铸 ydToken 后重试一次")
                ok_fp, why_fp = ensure_fingerprint(sess, account, force=True)
                print(f"       {'✅' if ok_fp else '⚠️'} {why_fp}")
                if ok_fp:
                    try:
                        res["signin"] = do_signin(sess, account)
                        signin_exc = None
                    except Exception as exc2:  # noqa: BLE001
                        signin_exc = exc2
        if res["signin"]:
            ic = {"success": "✅", "already": "⏭"}.get(res["signin"]["status"], "❌")
            print(f"    {ic} {res['signin']['summary']}")
        else:
            print(f"    ❌ 签到失败：{signin_exc}")
            res["signin"] = {"status": "error",
                             "summary": f"签到失败：{signin_exc}", "points": 0}
            res["errors"].append(f"签到失败：{signin_exc}")

    if ENABLE_BROWSE:
        print("[2] 浏览任务")
        try:
            res["browse"] = do_browse(sess, account)
            if res["browse"]["error"]:
                res["errors"].append(res["browse"]["error"])
            if res["browse"]["failed"]:
                res["errors"].append(f"浏览任务异常 {len(res['browse']['failed'])} 个")
        except Exception as exc:  # noqa: BLE001
            print(f"    ❌ 浏览失败：{exc}")
            res["errors"].append(f"浏览失败：{exc}")

    if ENABLE_CLAIM:
        print("[3] 领取待领积分")
        try:
            res["claim"] = do_claim(sess, account)
            ic = {"success": "✅", "none": "⏭", "dry": "🧪"}.get(res["claim"]["status"], "❌")
            print(f"    {ic} {res['claim']['summary']}")
            if res["claim"]["status"] == "fail":
                res["errors"].append("领取积分失败")
        except Exception as exc:  # noqa: BLE001
            print(f"    ❌ 领取失败：{exc}")
            res["claim"] = {"status": "error", "summary": f"领取失败：{exc}", "points": 0}
            res["errors"].append(f"领取失败：{exc}")

    if ENABLE_QUIZ:
        print("[4] 答题得红包")
        preset: Optional[Dict[str, str]] = None
        if ANSWERS_FILE:
            try:
                preset = json.load(open(ANSWERS_FILE, encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                print(f"    ❌ 读取答案文件失败：{exc}")
        before = {} if FETCH_ONLY else fetch_points(sess, account)
        if ENABLE_QUIZ:
            # ★ 首次运行就把题库文件建出来（空壳带表头），之后只追加/更新
            bank_ensure_file()
        try:
            res["quiz"] = do_quiz(sess, account, preset)
            # 自愈：指纹过期/缺项会回 500「设备异常」→ 重补一次指纹再试
            if res["quiz"].get("error") and "设备异常" in str(res["quiz"]["error"]):
                print("    🔄 检测到 500 设备异常，重新补齐指纹后重试一次")
                ok_fp, why_fp = ensure_fingerprint(sess, account, force=True)
                print(f"       {'✅' if ok_fp else '⚠️'} {why_fp}")
                if ok_fp:
                    res["quiz"] = do_quiz(sess, account, preset)
            q = res["quiz"]
            print(f"    {'✅' if not q['needs'] and not q['error'] else '⚠️'} {q['summary']}")
            for item in q["answered"]:
                print(f"      · {item}")
            for item in q["needs"]:
                print(f"      ⚠️ 待处理：{item}")
            if q["error"]:
                print(f"      ❌ {q['error']}")
            if q["status"] in ("error", "expired"):
                res["errors"].append(f"答题：{q['error'] or q['summary']}")
        except Exception as exc:  # noqa: BLE001
            print(f"    ❌ 答题失败：{exc}")
            res["quiz"] = {"status": "error", "questions": [], "answered": [], "points": 0,
                           "needs": [], "raw_home": {}, "auth_error": "", "error": str(exc),
                           "summary": f"答题失败：{exc}"}
            res["errors"].append(f"答题失败：{exc}")
        if not FETCH_ONLY:
            after = fetch_points(sess, account)
            res["points_line"] = format_points(before, after)
            if res["points_line"]:
                print(f"    {res['points_line']}")
            if FETCH_ONLY and res["quiz"] and res["quiz"].get("questions"):
                path = f"questions_{account['name']}.json"
                json.dump(res["quiz"]["questions"], open(path, "w", encoding="utf-8"),
                          ensure_ascii=False, indent=2)
                print(f"    📝 题目已写入 {path}")

    print("[5] 积分快照")
    try:
        res["snapshot"] = fetch_snapshot(sess, account)
        s = res["snapshot"]
        if res.get("points_line"):
            pass    # 答题已给出「当前积分 + 本次变化」，避免重复打印
        elif s.get("ok"):
            print(f"    总 {s.get('total')} / 已生效 {s.get('effective')} / 待生效 {s.get('pending')} 分")
            print(f"    · memberInfo 原始：totalPoints={s.get('raw_total_field')} / "
                  f"effectingPoints={s.get('raw_effecting_field')}（← 待生效） / "
                  f"pendingPoints={s.get('raw_pending_field')}（前端不读）")
        else:
            print(f"    ⚠️ 未取到（{s.get('reason')}）")
    except Exception as exc:  # noqa: BLE001
        print(f"    ⚠️ 快照失败：{exc}")

    return res


def build_summary(results: List[Dict[str, Any]]) -> Tuple[str, str]:
    gained = 0
    for r in results:
        if r["signin"] and r["signin"].get("points"):
            gained += int(r["signin"]["points"])
        if r["claim"] and r["claim"].get("points"):
            gained += int(r["claim"]["points"])
    problems = sum(len(r["errors"]) for r in results)
    relogin = sum(1 for r in results if r["cred"].get("source") == "login")

    head = f"✅ {len(results)} 个账号完成"
    if relogin:
        head += f"，{relogin} 个自动换证"
    if gained:
        head += f"，本次入账 +{gained} 分"
    if problems:
        head += f"，⚠️ {problems} 处异常"
    if DRY_RUN:
        head = "[演练] " + head

    lines = [f"时间：{_now()}", f"结果：{head}", ""]
    for r in results:
        lines.append(f"【{r['account']}】")
        c = r["cred"]
        if c:
            icon = {"alive": "✅", "expired": "⛔", "unknown": "⚠️"}.get(c["state"], "⚠️")
            lines.append(f"  {icon} 凭证：{c['detail']}")
        if r.get("expired"):
            lines.append("  ⛔ 已跳过签到/浏览/领取/答题")
        if r["signin"]:
            icon = {"success": "✅", "already": "⏭"}.get(r["signin"]["status"], "❌")
            lines.append(f"  {icon} 签到：{r['signin']['summary']}")
        if r["browse"]:
            b = r["browse"]
            if b["error"]:
                lines.append(f"  ❌ 浏览：{b['error']}")
            else:
                parts = []
                if b["browsed"]:
                    parts.append(f"完成 {len(b['browsed'])} 个")
                if b["done_before"]:
                    parts.append(f"今日已完成 {len(b['done_before'])} 个")
                if b["failed"]:
                    parts.append(f"异常 {len(b['failed'])} 个")
                lines.append(f"  {'✅' if not b['failed'] else '⚠️'} 浏览："
                             f"{'，'.join(parts) or '无待做任务'}"
                             + (f"（+{b['points']} 分待生效）" if b["points"] else ""))
                for t in b["failed"]:
                    lines.append(f"      ❌ {t}")
        if r["claim"]:
            icon = {"success": "✅", "none": "⏭", "dry": "🧪"}.get(r["claim"]["status"], "❌")
            lines.append(f"  {icon} 领取：{r['claim']['summary']}")
        # ★ 2026-10-06 按用户要求：汇总**不再**输出「🙋 需人工 N 个（… 等）」这一行。
        #   需人工任务的数量/名称仍保留在 `[2] 浏览任务` 的明细里（`需人工 N 条`），
        #   推送只留「凭证/签到/浏览/领取/答题/积分」几条，更干净。
        q = r.get("quiz")
        if q:
            lines.append(f"  {'⚠️' if q['needs'] or q['error'] else '✅'} 答题：{q['summary']}")
            for item in q["answered"]:
                lines.append(f"      · {item}")
            for item in q["needs"]:
                lines.append(f"      ⚠️ 待处理：{item}")
            if q["error"]:
                lines.append(f"      ❌ {q['error']}")
        if r.get("points_line"):
            lines.append(f"  {r['points_line']}")          # 答题已含「总 X + 本次变化」
        else:
            s = r["snapshot"]
            if s:
                if s.get("ok"):
                    line = (f"  💰 积分：总 {s.get('total')}（已生效 {s.get('effective')} / "
                            f"待生效 {s.get('pending')}）")
                    if s.get("pending"):
                        line += "　待生效 T+3 转入"
                    if s.get("nickname"):
                        line += f"　{s.get('nickname')}"
                    lines.append(line)
                else:
                    lines.append(f"  💰 积分：未取到（{s.get('reason')}）")
        lines.append("")
    lines.append("—— 呆呆面板 · 众安积分一条龙")
    return head, "\n".join(lines).strip()


def main() -> int:
    t0 = time.time()

    if SHOW_ONLY:
        print(f"众安积分 · 账号来源    {_now()}")
        print(f"YYB 地址 {YYB_BASE or '⚠️ 未配置（global_config.json 缺 middle_platform）'}")
        print(f"凭证缓存 {CRED_FILE}")
        print(f"配置文件 {GLOBAL_CONFIG_FILE}"
              f"{'' if GLOBAL_CONFIG else '（未读到）'}")
        if GLOBAL_CONFIG.get("accounts"):
            cached_names = {a.get("name") for a in load_cred_cache()}
            for item in GLOBAL_CONFIG.get("accounts") or []:
                if not isinstance(item, dict):
                    continue
                nm = str(item.get("alias") or "?")
                sc = item.get("scripts")
                on = True if not isinstance(sc, dict) else bool(sc.get("zhongan"))
                if not on:
                    print(f"  ⏭️  {nm}  未启用（scripts.zhongan=false）→ 跳过")
                    continue
                ref = str(item.get("openid") or "").strip()
                hit = "凭证缓存已命中" if nm in cached_names else "缓存无 → 首跑自动换证"
                print(f"  ✅ {nm}  ref={ref or '⚠️ 无 openid（换证/答题不可用）'}  {hit}")
            if not accounts_from_global(GLOBAL_CONFIG, load_cred_cache()):
                print("  ⚠️ 没有任何启用众安的账号 → 运行时会直接退出")
        else:
            print("  （没有 accounts，回退 env / 凭证缓存）")
            for a in load_cred_cache():
                own = a.get("yyb_ref") or ""
                print(f"  【{a['name']}】accessKey {mask(a['access_key'])} "
                      f"channel {a.get('channel')} | YYB ref {acc_ref(a)}"
                      f"{'' if own else '（继承全局）'}")
        print(f"答题题库 {bank_stats()}")
        return 0

    accounts = load_accounts()
    if not accounts:
        print(f"⚠️ 没有可跑的账号：{GLOBAL_CONFIG_FILE} 里没有 alias 且 scripts.zhongan=true 的账号"
              " —— 本次无事可做")
        return 0
    _modes = " + ".join(n for n, on in (("签到", ENABLE_SIGNIN), ("浏览", ENABLE_BROWSE),
                                        ("领取", ENABLE_CLAIM), ("答题", ENABLE_QUIZ)) if on)
    print(f"众安积分 · 一条龙（换证 + {_modes or '什么都不做'}）  {_now()}")
    print(f"账号 {len(accounts)} 个 | 签到={ENABLE_SIGNIN} 浏览={ENABLE_BROWSE} "
          f"领取={ENABLE_CLAIM} 答题={ENABLE_QUIZ} | 自动换证={AUTO_LOGIN} | "
          f"判题={('→'.join(AI_MODELS)) if AI_API_KEY else '未配置'}"
          f"{'（答题前测速选最快）' if AI_PROBE_ENABLED and AI_API_KEY else ''} | "
          f"停留 {DWELL_MIN:.0f}-{DWELL_MAX:.0f}s | 缓存 {CRED_FILE} | DRY_RUN={DRY_RUN}")

    results = [run_account(acc) for acc in accounts]
    head, body = build_summary(results)

    print(f"\n{'=' * 62}")
    print(body)
    print(f"{'=' * 62}")
    print(f"耗时 {time.time() - t0:.1f}s")

    if not FETCH_ONLY and not DRY_RUN:
        push(PUSH_TITLE, body)
    elif FETCH_ONLY:
        print("🔕 [推送] fetch-only 模式，跳过推送")

    hard_fail = any(r.get("expired") or "error" in str(r["cred"].get("state"))
                    for r in results)
    return 1 if (hard_fail or any(r["errors"] for r in results)) else 0


if __name__ == "__main__":
    raise SystemExit(main())
