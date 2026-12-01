// 通过 Chrome CDP 在目标页面上下文完成 WAF 参数生成 + 业务请求
// 用法: node waf_sign_chrome.js <cfg.json>
// cfg.json: { html, target, headers, body, cookie }
const fs = require('fs')
const os = require('os')
const path = require('path')
const { spawn } = require('child_process')

const PORT = 9000 + Math.floor(Math.random() * 800)
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'))
const target = cfg.target
const bodyB64 = Buffer.from(cfg.html, 'utf8').toString('base64')

function findChrome() {
  const candidates = [
    process.env.CHROME_PATH,
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/google-chrome',
    '/usr/bin/msedge',
    '/snap/bin/chromium'
  ].filter(Boolean)
  for (const p of candidates) {
    try { if (fs.existsSync(p)) return p } catch (e) { }
  }
  return candidates[0]
}

function parseCookies(s) {
  const out = {}
  for (const part of String(s || '').split(';')) {
    const i = part.indexOf('=')
    if (i > 0) out[part.slice(0, i).trim()] = part.slice(i + 1).trim()
  }
  return out
}

const cookies = parseCookies(cfg.cookie)
const userDir = path.join(os.tmpdir(), 'chrome-sign-' + Date.now())
const chromeArgs = [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--remote-debugging-port=' + PORT, '--user-data-dir=' + userDir, 'about:blank'
]
if (process.platform === 'linux') {
  chromeArgs.push('--no-sandbox', '--disable-dev-shm-usage')
}
const chrome = spawn(findChrome(), chromeArgs, { stdio: 'ignore' })

const sleep = (ms) => new Promise(r => setTimeout(r, ms))
const out = (s) => process.stdout.write(s)

async function waitDevtools() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/version`)
      if (r.ok) return
    } catch (e) { }
    await sleep(250)
  }
  throw new Error('devtools not ready')
}

function finish(ws, code) {
  try { ws && ws.close() } catch (e) { }
  try { chrome.kill() } catch (e) { }
  process.exit(code)
}

async function main() {
  await waitDevtools()
  const tab = await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, { method: 'PUT' })
  const info = await tab.json()
  const ws = new WebSocket(info.webSocketDebuggerUrl)

  let msgId = 0
  let captured = null
  let evalId = -1
  const send = (method, params) => { const id = ++msgId; ws.send(JSON.stringify({ id, method, params: params || {} })); return id }

  await new Promise((resolve) => { ws.onopen = resolve })

  ws.onmessage = (ev) => {
    let msg
    try { msg = JSON.parse(ev.data) } catch (e) { return }

    if (msg.method === 'Fetch.requestPaused') {
      const { requestId, request } = msg.params
      const url = request.url
      // 业务 POST 放行（我们自己的签到请求）
      if (request.method === 'POST') {
        send('Fetch.continueRequest', { requestId })
        return
      }
      // 脚本生成的带参数跳转：截获参数并阻止导航
      if (url.includes('sign/info') && url.includes('encode__')) {
        if (captured) { send('Fetch.continueRequest', { requestId }); return }
        captured = url.split('?')[1] || ''
        send('Fetch.failRequest', { requestId, errorReason: 'Aborted' })
        setTimeout(() => doFetch(), 200)
        return
      }
      // 首次 GET：返回挑战页
      if (url.includes('sign/info') && request.method === 'GET') {
        send('Fetch.fulfillRequest', {
          requestId, responseCode: 200,
          responseHeaders: [{ name: 'Content-Type', value: 'text/html; charset=utf-8' }],
          body: bodyB64
        })
        return
      }
      send('Fetch.continueRequest', { requestId })
      return
    }

    if (msg.id === evalId && msg.result && msg.result.result) {
      const v = msg.result.result.value
      out(v === undefined ? 'ERR:empty' : String(v))
      finish(ws, 0)
    }
  }

  function doFetch() {
    const url = target + '?' + captured
    const expression = `
      fetch(${JSON.stringify(url)}, {
        method: 'POST',
        headers: ${JSON.stringify(cfg.headers)},
        body: ${JSON.stringify(cfg.body)},
        credentials: 'include'
      }).then(async r => JSON.stringify({status:r.status, ct:r.headers.get('content-type'), body: await r.text()}))
        .catch(e => 'ERR:' + e.message)
    `
    evalId = send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })
  }

  send('Page.enable')
  send('Network.enable')
  send('Runtime.enable')
  send('Fetch.enable', { patterns: [{ urlPattern: '*', requestStage: 'Request' }] })
  await sleep(200)

  for (const [name, value] of Object.entries(cookies)) {
    send('Network.setCookie', { name, value, domain: 'mweb.mos.csvw.com', path: '/' })
  }
  await sleep(200)
  send('Page.navigate', { url: target })

  setTimeout(() => {
    out(captured ? 'ERR:timeout_after_capture' : 'ERR:timeout')
    finish(ws, 1)
  }, 20000)
}

main().catch((e) => {
  out('ERR:' + e.message)
  try { chrome.kill() } catch (e2) { }
  process.exit(1)
})