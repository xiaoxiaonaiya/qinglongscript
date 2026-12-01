import sys
import time
import json
import random
import hashlib
import os
import re
import base64
import uuid
import yaml
from urllib.parse import quote
from datetime import datetime, timedelta

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
  from notify import send as notify_send
except Exception:
  notify_send = None

# 解析 JWT 的 payload 部分
def decode_jwt_payload(token):
  if not token:
    return None
  try:
    parts = token.split('.')
    if len(parts) != 3:
      return None
    payload_b64 = parts[1]
    payload_b64 += '=' * (4 - len(payload_b64) % 4)
    payload_b64 = payload_b64.replace('-', '+').replace('_', '/')
    payload_json = base64.b64decode(payload_b64)
    return json.loads(payload_json)
  except Exception:
    return None


# 生成时间戳
def create_timestamp(figure=10):
  timestamp = time.time()
  power = figure - 10
  return str(int(timestamp * (10 ** power)))


# 获取uuid
def create_uuid(ver='v4', namespace=uuid.UUID, name=''):
  if ver == 'v4':
    return str(uuid.uuid4())
  elif ver == 'v3':
    return str(uuid.uuid3(namespace, name))
  elif ver == 'v5':
    return str(uuid.uuid5(namespace, name))
  return ''


# 读取yaml文件
def read_yaml(path='config.yaml'):
  with open(path, 'rb') as stream:
    return yaml.safe_load(stream)


# 去除 HTML 标签
def strip_html_tags(html):
  if not html:
    return ""
  return re.sub(r'<[^>]+>', '', html).strip()


# 读取环境变量
def get_environ(key, default='', output=True):
  value = os.environ.get(key)
  if value:
    return value
  if output:
    print('未填写环境变量 ' + key + ' 请添加')
  return default


# 是否青龙环境
def is_ql_env():
  try:
    QLAPI
    return True
  except NameError:
    return False


# 全局缓存数据
_global_cache_data = {}
_cache_file_path = os.path.join(os.path.dirname(__file__), 'svw_cache.json')


# 从JWT解析过期时间
def _get_expire_from_jwt(token):
  if not token:
    return None
  try:
    payload = decode_jwt_payload(token)
    if payload and 'exp' in payload:
      return int(payload['exp'] * 1000)
  except Exception:
    pass
  return None


# 初始化全局缓存（程序启动时调用）
def init_global_cache():
  global _global_cache_data
  try:
    if os.path.exists(_cache_file_path):
      with open(_cache_file_path, 'r', encoding='utf-8') as f:
        _global_cache_data = json.load(f)
      #_global_cache_data = {}
    else:
      _global_cache_data = {}
  except (json.JSONDecodeError, ValueError):
    _global_cache_data = {}
  except Exception as e:
    print(f'加载缓存文件失败: {e}')
    _global_cache_data = {}


# 刷新全局缓存到文件（程序结束时调用）
def flush_global_cache():
  global _global_cache_data
  try:
    with open(_cache_file_path, 'w', encoding='utf-8') as f:
      json.dump(_global_cache_data, f, ensure_ascii=False, indent=2)
    print('缓存文件已更新')
  except Exception as e:
    print(f'保存缓存文件失败: {e}')


# 生成x-sign签名
def generate_x_sign(url, method, data=None, params=None, sx_token=None, app_key=None):
  timestamp = create_timestamp(13)
  nonce = str(random.random())[2:]

  r = ""
  if method and method.lower() == "get":
    if params:
      r = "&".join([f"{k}={v}" for k, v in params.items()]) + "&"
    elif "?" in url:
      r = url.split("?")[1] + "&"
  elif method and method.lower() == "post":
    if data:
      r = json.dumps(data) if isinstance(data, dict) else data
    elif params:
      r = "&".join([f"{k}={v}" for k, v in params.items()]) + "&"

  if r == "{}" or r == "":
    r = ""

  if method and method.lower() == "get" and r:
    r = quote(r, safe='')
    replacements = [
      ('%20', '+'), ("'", '%27'), ('!', '%21'),
      ('~', '%7E'), ('(', '%28'), (')', '%29')
    ]
    for old, new in replacements:
      r = r.replace(old, new)

  if sx_token:
    sign_str = r + timestamp + nonce + app_key + sx_token
    sign = hashlib.sha1(sign_str.encode()).hexdigest()
  else:
    sign_str = r + timestamp + nonce + app_key
    sign = hashlib.md5(sign_str.encode()).hexdigest().lower()

  return {
    'x_sign': sign,
    'x_nonce': nonce,
    'x_timestamp': timestamp,
    'x_app_key': app_key
  }


# 生成随机设备ID
def generate_random_device_ids():
  android_version = random.randint(8, 16)
  uuid_hex = create_uuid().replace('-', '')
  random_16 = uuid_hex[8:24]
  app_version = '4.2.6'
  device_model = '23127PN0CC'
  did = f'VW_APP_{device_model}_{uuid_hex}_{android_version}_{app_version}'
  device_id = f'vw{random_16}'
  web_id = f'vw{create_uuid()}'

  return {
    'did': did,
    'device_id': device_id,
    'web_id': web_id
  }


# 从 did 解析设备信息
def parse_device_info_from_did(did):
  parts = did.split('_')
  return {
    'model': parts[2],
    'systemVersion': parts[-2],
    'appVersion': parts[-1],
  }


# ==================== SVW 主类 ====================
class SVW:
  def __init__(self, account, password, did=None, device_id=None, web_id=None, task_whitelist=None, unified_msg=True,
               h5_config=None, app_config=None):
    self.account = str(account)
    self.password = password

    # 消息管理
    self.msg = []
    self.unified_msg = unified_msg
    self.task_whitelist = task_whitelist or []

    # 设备信息初始化：传入 → 缓存 → 随机生成
    user_cache = _global_cache_data.get(self.account, {})
    cached_device = user_cache.get('device_info', {})

    self.did = did or cached_device.get('did') or generate_random_device_ids()['did']
    self.device_id = device_id or cached_device.get('deviceId') or generate_random_device_ids()['device_id']
    self.web_id = web_id or cached_device.get('webId') or generate_random_device_ids()['web_id']

    # 设备认证状态
    self.is_auth = cached_device.get('isAuth', False)

    # Token 相关
    self.id_token = None
    self.server_token = None
    self.refresh_token = None
    self.sx_token = None
    self.user_id = None
    self.idp_id = None

    # H5 和 APP 配置
    self.h5_config = h5_config or {}
    self.app_config = app_config or {}

    self.article_read_done = False

    # v豆统计
    self.today_v_beans = 0
    self.total_v_beans = None

  # 记录消息
  def log(self, message, show_prefix=True):
    prefix = f'[{self.account}] ' if show_prefix else ''
    full_msg = f'{prefix}{message}'

    self.msg.append(full_msg)
    if not self.unified_msg:
      print(full_msg)

  # 输出动作提示
  def log_action(self, action):
    pass

  # 统一请求 + JSON 解析 + 业务码判断 + 异常日志
  def _request_json(self, action, method, url, success_code='000000', show_prefix=True, quiet=False,
                    timeout=15, **kwargs):
    """
    统一处理接口请求：成功返回响应 dict，失败返回 None。
    success_code 传 None 表示不校验业务码，能解析为 JSON 即视为成功。
    quiet=True 时失败不输出日志（用于会被上层重试的中间请求）。
    """
    try:
      resp = getattr(requests, method.lower())(url, timeout=timeout, **kwargs)
      payload = resp.json()
    except Exception as err:
      if not quiet:
        self.log(f'{action}异常: {err}', show_prefix=show_prefix)
      return None
    if success_code is None or str(payload.get('code')) == str(success_code):
      return payload
    if not quiet:
      reason = payload.get('message') or payload.get('description') or '未知错误'
      self.log(f'{action}失败: {reason}', show_prefix=show_prefix)
    return None

  # 只判断 HTTP 状态码的请求（部分接口不返回 JSON）
  def _request_ok(self, action, method, url, show_prefix=True, timeout=15, **kwargs):
    try:
      resp = getattr(requests, method.lower())(url, timeout=timeout, **kwargs)
    except Exception as err:
      self.log(f'{action}异常: {err}', show_prefix=show_prefix)
      return False
    if resp.status_code == 200:
      return True
    self.log(f'{action}失败: HTTP {resp.status_code}', show_prefix=show_prefix)
    return False

  # 保存服务端令牌响应（获取/刷新共用）
  def _apply_server_token(self, data, expires_key):
    self.server_token = f'{data["tokenType"]} {data["accessToken"]}'
    self.refresh_token = data['refreshToken']
    self.user_id = data.get('userId', self.user_id)
    self.save_cache(server_token_expires_in=data.get(expires_key))


  # 通过 Chrome 完成 WAF 参数生成与业务请求（新版挑战页依赖浏览器环境）
  def _chrome_sign(self, url, headers, body_text, html, cookie_str):
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'waf_sign_chrome.js')
    if not os.path.exists(script):
      self.log('缺少 waf_sign_chrome.js')
      return None

    import subprocess
    import tempfile

    cfg = {
      'html': html,
      'target': url,
      'headers': {k: v for k, v in headers.items() if k.lower() != 'cookie'},
      'body': body_text,
      'cookie': cookie_str,
    }
    cfg_path = None
    try:
      fd, cfg_path = tempfile.mkstemp(suffix='.json')
      with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False)
      proc = subprocess.run(['node', script, cfg_path], capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=90)
      output = (proc.stdout or '').strip()
    except Exception as err:
      self.log(f'浏览器参数生成异常: {err}')
      return None
    finally:
      if cfg_path:
        try:
          os.remove(cfg_path)
        except OSError:
          pass

    if not output or output.startswith('ERR:'):
      self.log(f'浏览器参数生成失败: {output or "无输出"}')
      return None
    try:
      data = json.loads(output)
    except Exception as err:
      self.log(f'浏览器结果解析失败: {err}')
      return None
    return data.get('status'), data.get('ct', ''), data.get('body', '')

  # 从响应数据提取并累计v豆
  def _add_v_beans(self, data, action=''):
    v = 0
    if isinstance(data, dict):
      v = data.get('vBeans') or data.get('vBean') or 0
    if v:
      self.today_v_beans += v
      if action:
        self.log(f'{action}获得{v}v豆', show_prefix=False)

  # ==================== 缓存管理 ====================
  # 检查token是否过期
  def _is_token_expired(self, token_data):
    if not token_data:
      return True

    if isinstance(token_data, str):
      return False

    if isinstance(token_data, dict):
      expire_time = token_data.get('t')
      if expire_time:
        current_time = int(time.time() * 1000)
        return current_time >= expire_time
      return True

    return True

  # 格式化token用于缓存
  def _format_token_for_cache(self, token_value, expires_in=None):
    if expires_in is None:
      return token_value

    # 计算过期时间戳（毫秒）
    expire_time = int(time.time() * 1000) + (expires_in * 1000)

    return {
      'v': token_value,
      't': expire_time
    }

  # 从缓存提取token值
  def _extract_token_value(self, token_data):
    if not token_data:
      return None

    if isinstance(token_data, str):
      return token_data

    if isinstance(token_data, dict):
      if not self._is_token_expired(token_data):
        return token_data.get('v')
      return None

    return None

  # 加载缓存
  def load_cache(self):
    try:
      user_cache = _global_cache_data.get(self.account, {})
      if user_cache:
        id_token_data = user_cache.get('id_token')
        self.id_token = self._extract_token_value(id_token_data)

        server_token_data = user_cache.get('server_token')
        self.server_token = self._extract_token_value(server_token_data)

        self.refresh_token = user_cache.get('refresh_token')

        sx_token_data = user_cache.get('sx_token')
        self.sx_token = self._extract_token_value(sx_token_data)

        self.user_id = user_cache.get('user_id')
        self.idp_id = user_cache.get('idp_id')

        # 判断缓存是否有效：优先检查 server_token，其次检查 id_token
        if self.server_token:
          return True
        elif self.id_token:
          return True
        else:
          return False
      else:
        return False
    except Exception as e:
      self.log(f'加载缓存失败: {e}')
      return False

  # 保存缓存
  def save_cache(self, id_token_expires_in=None, server_token_expires_in=None):
    try:
      # 处理过期时间：如果传入的 expires_in 为 None，从 JWT 解析
      if id_token_expires_in is None and self.id_token:
        id_token_expires_in = _get_expire_from_jwt(self.id_token)
      if server_token_expires_in is None and self.server_token:
        # server_token 可能是 "Bearer xxx" 格式，需要提取 JWT 部分
        token = self.server_token.replace('Bearer ', '') if self.server_token.startswith(
          'Bearer ') else self.server_token
        server_token_expires_in = _get_expire_from_jwt(token)

      # 格式化 token
      id_token_to_save = self._format_token_for_cache(
        self.id_token, id_token_expires_in
      ) if self.id_token else None

      server_token_to_save = self._format_token_for_cache(
        self.server_token, server_token_expires_in
      ) if self.server_token else None

      # 更新全局缓存
      _global_cache_data[self.account] = {
        'id_token': id_token_to_save,
        'server_token': server_token_to_save,
        'refresh_token': self.refresh_token,
        'sx_token': self.sx_token,
        'user_id': self.user_id,
        'idp_id': self.idp_id,
        'device_info': {
          'did': self.did,
          'deviceId': self.device_id,
          'webId': self.web_id,
          'isAuth': self.is_auth
        }
      }


      return True
    except Exception as e:
      self.log(f'缓存保存失败: {e}')
      return False

  # ==================== 认证系统 ====================
  # 密码登录
  def pwd_login(self):
    self.log_action('密码登录')

    url = 'https://api.mos.csvw.com/mos/security/api/v1/app/actions/pwdlogin'
    headers = self._build_app_headers()
    body = {
      'brand': 'vw',
      'deviceId': self.did,
      'deviceType': 'android',
      'mobile': self.account,
      'pwd': self.password,
      'scope': 'openid',
      'picContent': '',
      'picTicket': ''
    }

    try:
      res = requests.post(url, headers=headers, json=body).json()
      if res['code'] == '000000':
        self.id_token = res['data']['idToken']
        self.user_id = res['data']['userId']
        id_token_expires_in = res['data'].get('expiresIn')

        # 解析 JWT 获取 idpId
        jwt_payload = decode_jwt_payload(self.id_token)
        if jwt_payload:
          self.idp_id = jwt_payload.get('sub')

        self.save_cache(id_token_expires_in=id_token_expires_in)
        return True, None, None
      else:
        error_code = res.get('code', 'Unknown')
        error_msg = res.get('description') or res.get('message', '未知错误')
        return False, error_code, error_msg
    except Exception as e:
      self.log(f'登录异常: {e}')
      return False, None, str(e)

  # 获取短信验证码
  def get_sms_code(self):
    self.log_action('获取短信验证码')

    url = 'https://api.mos.csvw.com/mos/security/api/v1/smsCode/getSmsCode/loginAndRegister'
    headers = self._build_app_headers()
    headers['Content-Type'] = 'application/x-www-form-urlencoded'

    data = {
      'mobile': self.account,
      'type': 'login',
      'brand': 'vw'
    }

    payload = self._request_json('获取验证码', 'POST', url, headers=headers, data=data)
    if payload is None:
      return False
    return True

  # 验证码登录
  def sms_login(self, sms_code):
    self.log_action('验证码登录')

    url = 'https://api.mos.csvw.com/mos/security/api/v2/app/actions/loginAndRegister'
    headers = self._build_app_headers()
    body = {
      'brand': 'vw',
      'deviceId': self.did,
      'deviceType': 'android',
      'mobile': self.account,
      'smsCode': sms_code,
      'scope': 'openid',
      'picContent': '',
      'picTicket': '',
      'consentTypeList': 'app_agreement,app_privacy',
      'isNeedSign': True,
    }

    try:
      res = requests.post(url, headers=headers, json=body).json()
      if res['code'] == '000000':
        self.id_token = res['data']['idToken']
        self.user_id = res['data']['userId']
        self.refresh_token = res['data']['refreshToken']
        id_token_expires_in = res['data'].get('expireIn')

        # 解析 JWT 获取 idpId
        jwt_payload = decode_jwt_payload(self.id_token)
        if jwt_payload:
          self.idp_id = jwt_payload.get('sub')

        self.save_cache(id_token_expires_in=id_token_expires_in)
        return True
      else:
        error_code = res.get('code', 'Unknown')
        error_msg = res.get('description') or res.get('message', '未知错误')
        self.log(f'验证码登录失败: Code=[{error_code}], Message={error_msg}')
        return False
    except Exception as e:
      self.log(f'验证码登录异常: {e}')
      return False

  # 从环境变量解析当前账号的验证码
  def _parse_sms_code_from_env(self):
    """
    从环境变量 SVW_SMS_CODES 解析当前账号的验证码

    环境变量格式：
    - 账号之间用 & 分隔
    - 账号和验证码用 # 分隔
    """
    env_value = get_environ('SVW_SMS_CODES', '', False)
    if not env_value:
      return ''

    # 按账号分割
    accounts = env_value.split('&')
    for account_code in accounts:
      if not account_code:
        continue
      # 按账号和验证码分割
      parts = account_code.split('#')
      if len(parts) == 2:
        account, code = parts
        if account == self.account:
          return code

    return ''

  # 等待用户输入验证码
  def wait_for_sms_code(self, timeout_minutes=4):
    ql_flag = is_ql_env()
    timeout_seconds = timeout_minutes * 60
    end_time = datetime.now() + timedelta(seconds=timeout_seconds)

    if ql_flag:
      print(f'\n[{self.account}] ========== 请将短信验证码配置环境变量[SVW_SMS_CODES]后运行 ==========')
      sms_code = self._parse_sms_code_from_env()
      if sms_code:
        print(f'\n[{self.account}] 已从环境变量获取验证码')
        return sms_code
      else:
        print(f'\n[{self.account}] 未配置环境变量[SVW_SMS_CODES], 请配置后再次运行')
        return None
    else:
      print(f'\n[{self.account}] ========== 请输入短信验证码 ==========')
    print(f'[{self.account}] 超时时间: {timeout_minutes}分钟')
    print(f'[{self.account}] ========================================')

    while datetime.now() < end_time:
      remaining_seconds = int((end_time - datetime.now()).total_seconds())

      if remaining_seconds <= 0:
        break

      remaining_minutes = remaining_seconds // 60
      remaining_secs = remaining_seconds % 60

      try:
        # 本地环境：显示倒计时并等待输入
        sms_code = input(f'\r[{self.account}] 剩余时间: {remaining_minutes}分{remaining_secs:02d}秒，请输入验证码 > ').strip()
        if sms_code:
          print(f'\n[{self.account}] 已接收验证码输入')
          return sms_code

      except (EOFError, KeyboardInterrupt):
        print(f'\n[{self.account}] 检测到中断，退出验证码输入')
        return None
      except Exception:
        # 忽略其他输入异常
        pass

    print(f'\n[{self.account}] ========== 验证码输入超时 ==========')
    return None

  # 获取服务端令牌
  def get_server_token(self):
    if not self.id_token:
      self.log('缺少id_token,请先登录!')
      return False

    self.log_action('获取服务端令牌')

    url = 'https://api.mos.csvw.com/mos/security/api/v1/app/token'
    headers = self._build_app_headers()
    headers['NOT_NEED_TOKEN'] = 'NOT_NEED_TOKEN'
    body = {
      'consentTypeList': 'app_privacy,app_agreement',
      'idToken': self.id_token,
      'isNeedSign': True,
      'scope': 'openid'
    }

    payload = self._request_json('获取服务端令牌', 'POST', url, headers=headers, json=body)
    if payload is None:
      return False
    self._apply_server_token(payload['data'], 'expiresIn')
    return True

  # 设备上报
  def upload_device(self):
    self.log_action('设备上报')

    url = 'https://api.mos.csvw.com/mos/security/api/v1/mdm/uploadDevice'
    headers = self._build_app_headers()

    # 从 did 解析设备信息
    device_info = parse_device_info_from_did(self.did)

    body = {
      'appBuild': '276',
      'appName': '上汽大众',
      'deviceId': self.device_id,
      'deviceInfo': '',
      'locallizedModel': '',
      'deviceName': 'Xiaomi',
      'systemName': 'android',
      'did': self.did,
      'appBrand': 'vw',
      'deviceBrand': 'vw',
      'terminalType': 'app',
      'model': device_info['model'],
      'systemVersion': device_info['systemVersion'],
      'appVersion': device_info['appVersion']
    }

    payload = self._request_json('设备上报', 'POST', url, headers=headers, json=body)
    if payload is None:
      return False
    return True

  # 设备认证
  def device_auth(self):
    if not self.server_token or not self.user_id:
      self.log('缺少server_token或user_id，无法进行设备认证')
      return False

    if not self.upload_device():
      self.log('设备上报失败，跳过设备认证')
      return False

    self.log_action('设备认证')

    url = 'https://api.mos.csvw.com/mos/security/api/v1/mdm/updateAccount'
    headers = self._build_app_headers(need_auth=True)
    body = {
      'deviceId': self.device_id,
      'did': self.did,
      'email': '',
      'phone': self.account,
      'status': 'active',
      'terminalType': 'app',
      'userBrand': 'vw',
      'userId': str(self.user_id)
    }

    payload = self._request_json('设备认证', 'POST', url, headers=headers, json=body)
    if payload is None:
      return False
    self.is_auth = True
    return True

  # 获取用户令牌
  def get_sx_token(self):
    if not self.server_token or not self.user_id:
      self.log('缺少server_token或user_id!')
      return False

    self.log_action('获取用户令牌')

    url = f'https://api.mos.csvw.com/mos/operation/home/api/v2/users/{self.user_id}/getSxToken'
    headers = self._build_app_headers(need_auth=True)

    payload = self._request_json('获取用户令牌', 'GET', url, headers=headers)
    if payload is None:
      return False
    self.sx_token = payload['data']['userToken']
    return True

  # 刷新服务端令牌
  def refresh_server_token(self):
    if not self.refresh_token:
      self.log('缺少refresh_token，无法刷新!')
      return False

    self.log_action('刷新服务端令牌')

    url = 'https://api.mos.csvw.com/mos/security/api/v1/app/at/actions/refresh'
    headers = self._build_app_headers()
    body = {
      'refreshToken': self.refresh_token,
      'scope': 'user'
    }

    payload = self._request_json('刷新服务端令牌', 'PUT', url, headers=headers, json=body, quiet=True)
    if payload is None:
      return False
    self._apply_server_token(payload['data'], 'expireIn')
    return True

  # 刷新用户令牌
  def refresh_sx_token(self):
    if not self.server_token or not self.user_id or not self.sx_token:
      self.log('缺少必要参数!')
      return False

    self.log_action('刷新用户令牌')

    url = f'https://api.mos.csvw.com/mos/operation/home/api/v2/users/{self.user_id}/refreshSxToken'
    headers = self._build_app_headers(need_auth=True, need_sx_token=True)
    body = {'oldSxToken': self.sx_token}

    payload = self._request_json('刷新用户令牌', 'POST', url, headers=headers, json=body, quiet=True)
    if payload is None:
      return False
    self.sx_token = payload['data']['userToken']
    return True

  # 初始化token
  def init_tokens(self):
    need_sms_codes = ['510073']  # 需要验证码登录的错误码
    need_sms_keywords = ['验证码', '短信', 'sms']  # 请使用验证码登录

    def try_pwd_login():
      """尝试密码登录，失败时检查是否需要验证码登录"""
      success, error_code, error_msg = self.pwd_login()
      if success:
        return True, False  # 登录成功，不需要验证码

      # 优先检查错误码是否提示需要验证码登录
      if error_code and error_code in need_sms_codes:
        return False, True  # 登录失败，需要验证码登录

      # 检查错误信息是否提示需要验证码登录
      if error_msg and any(keyword in error_msg for keyword in need_sms_keywords):
        return False, True  # 登录失败，需要验证码登录

      self.log(f'密码登录失败: Code=[{error_code}], Message={error_msg}')
      return False, False  # 登录失败，不需要验证码登录

    def try_sms_login():
      """尝试验证码登录"""
      # 0. 优先检查环境变量是否已有验证码
      env_sms_code = self._parse_sms_code_from_env()
      if env_sms_code:
        self.log('检测到环境变量已有验证码，直接登录')
        if self.sms_login(env_sms_code):
          return True
        else:
          self.log('环境变量验证码登录失败,重新获取验证码')

      # 1. 发送验证码
      if not self.get_sms_code():
        self.log('获取验证码失败，无法继续')
        return False

      # 2. 等待输入验证码（4分钟超时）
      sms_code = self.wait_for_sms_code(timeout_minutes=4)
      if not sms_code:
        self.log('未输入验证码或输入超时，登录流程终止')
        return False

      # 3. 使用验证码登录
      if self.sms_login(sms_code):
        return True
      else:
        self.log('验证码登录失败')
        return False

    # ============ 主流程开始 ============
    # 1. 尝试从缓存加载
    if self.load_cache():
      if not self.server_token:
        if self.refresh_token:
          if not self.refresh_server_token():
            # 刷新失败，尝试重新登录
            pwd_success, need_sms = try_pwd_login()
            if pwd_success:
              self.get_server_token()
            elif need_sms:
              if not try_sms_login():
                return False
              self.get_server_token()
            else:
              return False
        else:
          # 没有refresh_token，直接尝试登录
          pwd_success, need_sms = try_pwd_login()
          if pwd_success:
            self.get_server_token()
          elif need_sms:
            if not try_sms_login():
              return False
            self.get_server_token()
          else:
            return False
      # 有server_token，继续
      if self.sx_token:
        if not self.refresh_sx_token():
          # 刷新用户令牌失败，放弃缓存，用账号密码重新登录
          pwd_success, need_sms = try_pwd_login()
          if pwd_success:
            self.get_server_token()
            self.get_sx_token()
          elif need_sms:
            if not try_sms_login():
              return False
            self.get_server_token()
            self.get_sx_token()
          else:
            return False
      elif self.server_token:
        self.get_sx_token()

    # 2. 无缓存，直接登录
    else:
      pwd_success, need_sms = try_pwd_login()
      if pwd_success:
        self.get_server_token()
        self.get_sx_token()
      elif need_sms:
        if not try_sms_login():
          return False
        self.get_server_token()
        self.get_sx_token()
      else:
        return False

    return bool(self.server_token)

  # ==================== 签到系统 ====================
  # 查询签到日历
  def get_sign_calendar(self):
    if not self.sx_token:
      self.log('缺少sx_token，跳过签到日历查询')
      return None
    if not self.user_id or not self.idp_id:
      self.log('缺少user_id或idp_id!')
      return None

    self.log_action('查询签到日历')

    url = 'https://mweb.mos.csvw.com/mos/operation/home/api/v3/user/sign/getInfo'
    params = {
      'type': 'task',
      'activityId': 'MOS_SX_Sign_1001',
      'brand': 'vw',
      'userId': self.user_id,
      'idpId': self.idp_id
    }
    headers = self._build_h5_headers(
      url='https://mweb.mos.csvw.com/mos/operation/home/api/v3/user/sign/getInfo',
      method='GET',
      need_auth=True,
      need_sx_token=True
    )
    payload = self._request_json('签到日历查询', 'GET', url, params=params, headers=headers)
    if payload is None:
      return None

    data = payload['data']
    current_status = data.get('currentSignStatus')
    sign_count = data.get('signCount')

    status_text = '已签到' if current_status else '未签到'
    self.log(f'签到日历查询成功，已连续签到{sign_count}天，今日{status_text}')

    if current_status:
      today_bean = next((item for item in data.get('beanList', []) if item.get('signTime') == '今天'), None)
      if today_bean:
        self._add_v_beans(today_bean, '今日签到')
      else:
        self.log('今日签到v豆未找到', show_prefix=False)

    return data

  # 执行签到
  def do_sign_in(self):
    if not self.sx_token:
      self.log('缺少sx_token，跳过签到')
      return False
    if not self.user_id or not self.idp_id:
      self.log('缺少user_id或idp_id!')
      return False

    self.log_action('执行签到')

    url = 'https://mweb.mos.csvw.com/mos/operation/home/api/v3/user/sign/info'
    headers = self._build_h5_headers(
      url=url,
      method='POST',
      need_auth=True,
      need_sx_token=True
    )
    body = {
      'brand': 'VW',
      'idpId': self.idp_id,
      'userId': str(self.user_id)
    }
    body_text = json.dumps(body, separators=(',', ':'), ensure_ascii=False)
    try:
      session = requests.Session()
      res = session.post(url, headers=headers, data=body_text, timeout=15)

      if 'text/html' in res.headers.get('Content-Type', ''):
        self.log('触发WAF，正在通过浏览器环境生成参数...')
        cookie_str = '; '.join('%s=%s' % (c.name, c.value) for c in session.cookies)
        result = self._chrome_sign(url, headers, body_text, res.text, cookie_str)
        if result is None:
          return False
        status, content_type, text = result
        if 'text/html' in content_type:
          self.log('WAF校验未通过')
          return False
        try:
          res_json = json.loads(text)
        except Exception as err:
          self.log(f'签到响应解析失败: {err}')
          return False
      else:
        res_json = res.json()
      if res_json.get('code') != '000000':
        reason = res_json.get('message') or res_json.get('description') or '未知错误'
        self.log(f'签到失败: {reason}')
        return False

      data = res_json.get('data', {})
      self.log(f'签到成功，已连续签到{data.get("signCount")}天')
      self._add_v_beans(data, '签到')
      return True
    except Exception as e:
      self.log(f'签到异常: {e}')
      return False

  # 签到流程
  def process_sign_in(self):
    calendar_data = self.get_sign_calendar()

    if calendar_data:
      current_status = calendar_data.get('currentSignStatus')
      if current_status:
        self.log(f'今日已完成签到，连续签到{calendar_data.get("signCount")}天')
      else:
        self.do_sign_in()
    else:
      self.log('签到状态查询失败')

  # ==================== 任务系统 ====================
  # 获取任务列表
  def get_task_list(self):
    if not self.sx_token:
      self.log('缺少sx_token，跳过任务列表获取')
      return None

    self.log_action('获取任务列表')

    url = 'https://mweb.mos.csvw.com/mossx/intgw/cop/ma/task/open/api/v2/userTaskShow/userTaskList'
    params = {'channel': 'TC10000000'}
    headers = self._build_h5_headers(
      url=url,
      method='GET',
      need_auth=True,
      need_sx_token=True
    )

    payload = self._request_json('获取任务列表', 'GET', url, params=params, headers=headers, success_code='00')
    if payload is None:
      return None

    task_list = payload.get('data', [])

    # 解析任务信息
    parsed_tasks = []
    for task in task_list:
      extend_info = task.get('extendInfoMap', {})
      parsed_tasks.append({
        'name': task.get('taskName', ''),
        'type': task.get('taskTypeName', ''),
        'completed': task.get('completeNumTotal', 0),
        'upper_limit': task.get('completeNumUpperLimit', 0),
        'award_count': extend_info.get('awardCount', 0),
        'raw': task
      })

    return parsed_tasks

  # 输出任务概要
  def print_task_summary(self, tasks):
    if not tasks:
      return

    self.log_action('输出任务概要')

    for task in tasks:
      task_name = task['name']
      task_type = task['type']
      completed = task['completed'] or 0
      upper_limit = task['upper_limit']
      award_count = task['award_count']

      in_whitelist = (not self.task_whitelist) or (task_name in self.task_whitelist)
      if not in_whitelist:
        continue

      limit_text = upper_limit if upper_limit is not None else '-'
      task_info = f'{task_type}-{task_name}-进度[{completed}/{limit_text}]-{award_count}积分/次'
      self.log(task_info, show_prefix=False)

  # 获取最大任务次数
  def get_max_task_limit(self, tasks):
    if not tasks:
      return 0  # 默认值

    max_limit = 1
    for task in tasks:
      limit = task.get('upper_limit') or 0
      if limit > max_limit:
        max_limit = limit

    return max_limit

  # 过滤白名单任务
  def filter_whitelist_tasks(self, tasks):
    if not self.task_whitelist:
      return tasks

    return [t for t in tasks if t['name'] in self.task_whitelist]

  # ==================== 文章互动 ====================
  # 获取文章列表
  def get_article_list(self, page_index=1, page_size=20):
    if not self.server_token or not self.sx_token or not self.user_id or not self.idp_id:
      self.log('缺少必要参数!')
      return None

    self.log_action('获取文章列表')

    url = 'https://api.mos.csvw.com/mos/operation/home/api/v2/app/brand/homePage/getArticleAndVideoDataPage'
    headers = self._build_app_headers(need_auth=True, need_sx_token=True)
    body = {
      'brand': 'vw',
      'categoryType': 'activity,recommend,drive,homeCard,sxTaskWarn,sxContentCollection,sxRecommendFriend,sxHotTopic,sxHotWindow,sxNearbyActivity,sxMallGoods,sxNearbyCarClub,sxDrive',
      'channel': 'app',
      'idpId': self.idp_id,
      'pageIndex': page_index,
      'pageSize': page_size,
      'size': 0,
      'sxToken': self.sx_token,
      'terminalType': 'android',
      'userId': str(self.user_id)
    }

    payload = self._request_json('获取文章列表', 'POST', url, headers=headers, json=body)
    if payload is None:
      return None

    page_data = payload.get('data', {}).get('pageData', [])
    total_count = payload.get('data', {}).get('totalCount', 0)

    # 解析文章信息
    articles = []
    for item in page_data:
      data_vo = item.get('dataVO') or {}
      article_id = data_vo.get('ugcId')
      if not article_id:
        continue
      articles.append({
        'id': article_id,
        'title': data_vo.get('title', ''),
        'isThumb': data_vo.get('isThumb'),
        'thumbNum': data_vo.get('thumbNum', 0),
        'commentNum': data_vo.get('commentNum', 0),
        'browseNum': data_vo.get('browseNum', 0),
        'contentType': data_vo.get('contentType')
      })

    return articles

  # 挑选未点赞文章
  def select_unliked_articles(self, articles, limit):
    if not articles:
      return []

    # 过滤出未点赞的文章（isThumb != 1）
    unliked = [a for a in articles if a.get('isThumb') != 1]
    # 按数量限制
    selected = unliked[:limit] if limit > 0 else unliked


    return selected

  # 文章点赞
  def do_like(self, article_id):
    if not self.server_token or not self.user_id:
      self.log('缺少必要参数!')
      return False

    url = 'https://api.mos.csvw.com/cms/home/community/dynamic/like'
    headers = self._build_app_headers(need_auth=True, need_sx_token=True)
    body = {
      'targetId': article_id,
      'likeOrNot': '1',
      'targetType': '0',
      'userId': str(self.user_id)
    }

    payload = self._request_json('文章点赞', 'PUT', url, headers=headers, json=body,
                                 success_code=200, show_prefix=False)
    if payload is None:
      return False

    like_qty = payload.get('data', {}).get('likeQty', '0')
    self.log(f'文章点赞成功，当前点赞数: {like_qty}', show_prefix=False)
    return True

  # 文章浏览
  def do_read_article(self, article_id):
    if not self.sx_token:
      return False

    # 检查是否已执行过阅读
    if self.article_read_done:
      return True

    url = 'https://m.svw-volkswagen.com/community-api/article/read'
    body = {'id': article_id}

    headers = self._build_h5_headers(
      url=url,
      method='PUT',
      need_sign=True,
      need_sx_token=True,
      referer=f'https://m.svw-volkswagen.com/community/article/article-detail?id={article_id}&viewType=1'
    )

    payload = self._request_json('文章浏览', 'PUT', url, headers=headers, json=body,
                                 success_code=200, show_prefix=False)
    if payload is None:
      return False

    self.log('文章浏览成功（今日已完成）', show_prefix=False)
    self.article_read_done = True
    return True

  # 文章分享
  def do_share_article(self, article_id):
    if not self.sx_token:
      return False

    url = 'https://m.svw-volkswagen.com/community-api/article/share-event'
    body = {
      'shareId': article_id,
      'sharingType': 1
    }

    headers = self._build_h5_headers(
      url=url,
      method='POST',
      need_sign=True,
      need_sx_token=True,
      referer=f'https://m.svw-volkswagen.com/community/article/article-detail?id={article_id}&viewType=1'
    )

    if not self._request_ok('文章分享', 'POST', url, headers=headers, json=body, show_prefix=False):
      return False

    self.log('文章分享成功', show_prefix=False)
    return True

  # 获取评论列表
  def get_comments(self, article_id, page=0, size=10):
    if not self.sx_token:
      return None

    url = 'https://m.svw-volkswagen.com/community-api/comment/art-comment-list'
    params = {
      'artId': article_id,
      'page': page,
      'size': size
    }

    headers = self._build_h5_headers(
      url=url,
      method='GET',
      need_sign=True,
      need_sx_token=True,
      referer=f'https://m.svw-volkswagen.com/community/article/article-detail?id={article_id}&viewType=1'
    )

    payload = self._request_json('获取评论列表', 'GET', url, params=params, headers=headers, success_code=200)
    return payload.get('rows', []) if payload else None

  # 发表评论
  def do_comment(self, article_id, content, parent_comm_id=None):
    if not self.sx_token:
      return False

    url = 'https://m.svw-volkswagen.com/community-api/comment/save'

    # 构建评论内容（HTML格式）
    comm_content_html = f'<p>{content}</p>'
    body = {
      'commPictureUrl': '',
      'replyLimit': 1,
      'artId': article_id,
      'contentCategory': 1,
      'parentCommId': parent_comm_id or '',
      'saveOrReply': 1,
      'commContent': comm_content_html,
      'mentions': [],
      'commContentWords': len(content)
    }

    headers = self._build_h5_headers(
      url=url,
      method='POST',
      need_sign=True,
      need_sx_token=True,
      referer=f'https://m.svw-volkswagen.com/community/article/article-detail?id={article_id}&viewType=1'
    )

    payload = self._request_json('发表评论', 'POST', url, headers=headers, json=body,
                                 success_code=200, show_prefix=False)
    if payload is None:
      return False

    self.log(f'发表评论成功: {content[:20]}...', show_prefix=False)
    return True

  # 处理文章互动
  def process_article_interactions(self, articles, tasks=None):
    if not articles:
      self.log('没有可操作的文章')
      return

    # 任务列表由主流程传入，避免重复请求
    if tasks is None:
      tasks = self.get_task_list()
    if not tasks:
      self.log('无法获取任务列表，跳过文章互动')
      return

    # 过滤白名单任务
    whitelist_tasks = self.filter_whitelist_tasks(tasks)

    # 解析任务次数与单次v豆奖励（点赞/分享/评论）
    kinds = (
      ('like', ('点赞', '喜欢'), '文章点赞'),
      ('share', ('分享',), '文章分享'),
      ('comment', ('评论', '互动'), '文章评论'),
    )
    limits = {'like': 0, 'share': 0, 'comment': 0}
    awards = {'like': 0, 'share': 0, 'comment': 0}

    for task in whitelist_tasks:
      kind, label = next(
        ((k, text) for k, words, text in kinds if any(word in task['name'] for word in words)),
        (None, None)
      )
      if not kind:
        continue

      limits[kind] = max(limits[kind], task['upper_limit'] - task['completed'])
      awards[kind] = max(awards[kind], task['award_count'])
      if task['completed'] > 0 and task['award_count']:
        gained = task['completed'] * task['award_count']
        self.today_v_beans += gained
        self.log(f'{label}已完成{task["completed"]}次，获得{gained}v豆', show_prefix=False)

    like_limit, share_limit, comment_limit = limits['like'], limits['share'], limits['comment']
    like_award, share_award, comment_award = awards['like'], awards['share'], awards['comment']

    # 如果没有需要执行的任务，直接返回
    if not any(limits.values()):
      self.log('所有互动任务已完成')
      return

    self.log_action('开始文章互动')

    # 限制文章数量
    article_count = min(len(articles), max(like_limit, share_limit, comment_limit))
    selected_articles = articles[:article_count]

    # 执行点赞
    if like_limit > 0:
      self.log(f'执行文章点赞（目标{like_limit}次）', show_prefix=False)
      like_success = 0
      for article in selected_articles[:like_limit]:
        if self.do_like(article['id']):
          like_success += 1
      if like_success and like_award:
        self.today_v_beans += like_success * like_award
        self.log(f'文章点赞获得{like_success * like_award}v豆（{like_success}次×{like_award}v豆/次）', show_prefix=False)

    # 执行阅读
    if selected_articles:
      self.do_read_article(selected_articles[0]['id'])

    # 执行分享
    if share_limit > 0:
      self.log(f'执行文章分享（目标{share_limit}次）', show_prefix=False)
      share_success = 0
      for article in selected_articles[:share_limit]:
        if self.do_share_article(article['id']):
          share_success += 1
      if share_success and share_award:
        self.today_v_beans += share_success * share_award
        self.log(f'文章分享获得{share_success * share_award}v豆（{share_success}次×{share_award}v豆/次）', show_prefix=False)

    # 执行评论（随机复制子评论）
    if comment_limit > 0:
      self.log(f'执行文章评论（目标{comment_limit}次）', show_prefix=False)
      comment_count = 0

      for article in selected_articles:
        if comment_count >= comment_limit:
          break

        # 获取评论列表
        comments = self.get_comments(article['id'], size=20)

        if comments:
          # 随机选择一条评论
          random_comment = random.choice(comments)
          comment_content = strip_html_tags(random_comment.get('commContent', ''))
          parent_id = random_comment.get('id')

          # 复制评论内容并回复评论
          if comment_content and parent_id:
            if self.do_comment(article['id'], comment_content, parent_comm_id=parent_id):
              comment_count += 1

      if comment_count and comment_award:
        self.today_v_beans += comment_count * comment_award
        self.log(f'文章评论获得{comment_count * comment_award}v豆（{comment_count}次×{comment_award}v豆/次）', show_prefix=False)

  # ==================== 用户信息 ====================
  # 查询账户v豆总量
  def get_member_info(self):
    if not self.server_token or not self.user_id:
      return None

    url = f'https://mweb.mos.csvw.com/mos/user/api/v1/app/member/social/info/users/{self.user_id}'
    headers = self._build_h5_headers(
      url=url,
      method='GET',
      need_auth=True,
      need_sx_token=True
    )

    payload = self._request_json('查询账户v豆', 'GET', url, headers=headers, show_prefix=False)
    if payload is None:
      return None

    self.total_v_beans = payload.get('data', {}).get('availablePoint')
    return self.total_v_beans

  # ==================== 占位方法 ====================
  # 抽奖
  def lottery(self):
    pass

  # 添加tingyun请求头
  def add_tingyun_header(self, url, method, data=None, params=None):
    return {}

  # 构建APP请求头
  # 构建通用请求头
  def _base_headers(self, user_agent):
    return {
      'User-Agent': user_agent,
      'Content-Type': 'application/json',
      'Timestamp': create_timestamp(13),
      'deviceId': self.device_id,
      'Did': self.did,
    }

  def _build_app_headers(self, need_auth=False, need_sx_token=False):
    headers = self._base_headers(self.app_config.get('user_agent', 'okhttp/4.12.0'))
    headers['OS'] = 'Android'
    headers['Nonce'] = create_uuid()
    headers['Authorization'] = self.server_token if need_auth else ''
    if need_sx_token and self.sx_token:
      headers['X-COP-accessToken'] = self.sx_token
    headers.update(self.add_tingyun_header('', 'POST'))
    return headers

  # 构建H5请求头
  def _build_h5_headers(self, url=None, method='GET', need_sign=False, need_sx_token=False, need_auth=False,
                        referer=None):
    headers = self._base_headers(self.h5_config.get(
      'user_agent',
      'Mozilla/5.0 (Linux; Android 16; 23127PN0CC Build/BP2A.250605.031.A3; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/142.0.7444.174 Mobile Safari/537.36 SVW Android'))
    headers['Referer'] = referer or self.h5_config.get('referer', 'https://mweb.mos.csvw.com/mos-mweb/app-misc/')
    if need_auth and self.server_token:
      headers['Authorization'] = self.server_token
    if need_sx_token and self.sx_token:
      headers['X-COP-accessToken'] = self.sx_token
    if need_sign and url:
      app_key = self.h5_config.get('app_key', 'SVW_COMMUNITY_H5')
      headers.update(generate_x_sign(url, method,
                                     sx_token=self.sx_token if need_sx_token else None,
                                     app_key=app_key))
    headers.update(self.add_tingyun_header(headers.get('Referer', ''), 'GET'))
    return headers

  # ==================== 主流程 ====================
  def main(self):
    self.msg = []  # 清空消息列表
    self.log(f'========== 账号[{self.account}]开始执行 ==========', show_prefix=False)

    # 1. 初始化 Token
    if not self.init_tokens():
      self.log('Token初始化失败！')
      self.flush_messages()
      return
    # 1.1 设备认证绑定
    if not self.is_auth:
      self.device_auth()
    # 1.2 保存缓存
    self.save_cache()

    # 2. 签到
    self.process_sign_in()

    # 3. 获取任务列表
    tasks = self.get_task_list()
    if tasks:
      self.print_task_summary(tasks)

      # 4. 获取文章列表并执行任务
      unliked_articles = []
      max_limit = self.get_max_task_limit(self.filter_whitelist_tasks(tasks))

      # 固定每页 20 篇，最多翻 5 页，凑够需要的未点赞文章就停
      for page_index in range(1, 6):
        remaining = max_limit - len(unliked_articles)
        if remaining <= 0:
          break
        articles = self.get_article_list(page_index, 20)
        if not articles:
          break
        unliked_articles.extend(self.select_unliked_articles(articles, remaining))
      self.process_article_interactions(unliked_articles, tasks)
    else:
      self.log('无法获取任务列表，跳过文章互动')

    # 5. 查询账户v豆总量（供全局汇总使用）
    self.get_member_info()

    self.log(f'========== 账号[{self.account}]执行完成 ==========', show_prefix=False)
    self.flush_messages()

  # 统一输出消息
  def flush_messages(self):
    if not self.msg:
      return
    content = '\n'.join(self.msg)
    if self.unified_msg:
      print(content)
    if notify_send:
      try:
        notify_send(f'上汽大众签到-{self.account}', content)
      except Exception as e:
        print(f'通知推送失败: {e}')


# ==================== 主程序入口 ====================
if __name__ == '__main__':
  # 初始化全局缓存
  init_global_cache()

  config = read_yaml('svw_config.yml')

  print(f'当前配置版本: {config.get("version")}')
  task_whitelist = config.get('task_whitelist', [])
  unified_msg = config.get('unified_msg', True)

  # H5 和 APP 配置
  h5_config = config.get('h5', {})
  app_config = config.get('app', {})

  # 串行执行各账号（避免多线程 input 冲突与缓存写竞争）
  account_instances = []
  for user in config.get('accounts', []):
    svw = SVW(
      account=user['account'],
      password=user['password'],
      did=user.get('did'),
      device_id=user.get('deviceId'),
      web_id=user.get('webId'),
      task_whitelist=task_whitelist,
      unified_msg=unified_msg,
      h5_config=h5_config,
      app_config=app_config
    )
    svw.main()
    account_instances.append(svw)

  # 所有账号结束后，统一刷新全局缓存到文件
  flush_global_cache()

  # v豆全局汇总
  print('\n========== v豆全局汇总 ==========')
  total_today = 0
  for svw in account_instances:
    total = svw.total_v_beans if svw.total_v_beans is not None else '查询失败'
    today = svw.today_v_beans
    if isinstance(today, int):
      total_today += today
    print(f'[{svw.account}] 拥有{total}v豆，今日获得{today}v豆')
  print(f'所有账号今日共获得 {total_today} v豆')
