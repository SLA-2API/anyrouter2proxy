/**
 * AnyRouter Node.js Proxy
 *
 * 负责：ACW WAF 挑战求解、Claude Code 请求特征注入、SSE 真流式转发、Cookie 维护。
 * 使用 Node.js 原生 http/https，不依赖 Anthropic SDK。
 *
 * 启动方式：
 *   cd node-proxy
 *   npm install
 *   npm start
 */

import crypto from 'crypto';
import http from 'http';
import https from 'https';
import zlib from 'zlib';
import { CookieJar } from 'tough-cookie';

const PORT = Number(process.env.NODE_PROXY_PORT || 4000);
const HOST = process.env.NODE_PROXY_HOST || '0.0.0.0';
const ANTHROPIC_BASE_URL = (process.env.ANYROUTER_BASE_URL || 'https://anyrouter.top').replace(/\/+$/, '');
const UPSTREAM_TIMEOUT_MS = Number(process.env.NODE_PROXY_TIMEOUT_MS || 300000);
const MAX_BODY_BYTES = Number(process.env.MAX_BODY_MB || 50) * 1024 * 1024;
const DEBUG = /^(1|true|yes|on)$/i.test(process.env.DEBUG_REQUEST_LOG || '');

const CLAUDE_CODE_UA = 'claude-cli/2.1.39 (external, cli)';
const BASE_BETA_FLAGS = ['claude-code-20250219', 'prompt-caching-scope-2026-01-05', 'effort-2025-11-24'];
const ADAPTIVE_THINKING_BETA = 'adaptive-thinking-2026-01-28';

// 全局 Cookie Jar，用于存储 WAF cookie
const cookieJar = new CookieJar();

const SENSITIVE_HEADERS = new Set(['x-api-key', 'authorization', 'cookie', 'set-cookie', 'proxy-authorization']);
const SKIP_HEADERS = new Set([
  'host', 'content-length', 'transfer-encoding', 'connection', 'keep-alive', 'upgrade',
  'accept-encoding', 'cookie', 'x-api-key', 'authorization', 'proxy-authorization',
  'proxy-connection', 'origin', 'referer',
]);

/**
 * 生成随机十六进制字符串
 */
function randomHex(length) {
  return crypto.randomBytes(Math.ceil(length / 2)).toString('hex').slice(0, length);
}

function maskSecret(value) {
  const text = String(value ?? '');
  if (!text) return '';
  if (text.length <= 12) return '***';
  return `${text.slice(0, 6)}...${text.slice(-4)}`;
}

function redactHeaders(headers) {
  const result = {};
  for (const [key, value] of Object.entries(headers)) {
    result[key] = SENSITIVE_HEADERS.has(key.toLowerCase()) ? maskSecret(value) : String(value);
  }
  return result;
}

/**
 * 读取请求体，带大小限制
 */
function readRequestBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        const error = new Error(`请求体超过上限（${MAX_BODY_BYTES} 字节）`);
        error.statusCode = 413;
        reject(error);
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

async function parseBody(req) {
  const raw = await readRequestBody(req);
  if (!raw.trim()) return {};
  try {
    return JSON.parse(raw);
  } catch {
    const error = new Error('请求体不是合法 JSON');
    error.statusCode = 400;
    throw error;
  }
}

/**
 * 从请求头提取 API Key
 */
function extractApiKey(headers) {
  if (headers['x-api-key']) {
    return headers['x-api-key'];
  }
  const auth = headers['authorization'] || '';
  if (auth.toLowerCase().startsWith('bearer ')) {
    return auth.slice(7);
  }
  return null;
}

/**
 * 解析 WAF 挑战并计算 cookie 值
 */
function solveWafChallenge(html) {
  const arg1Match = html.match(/var\s+arg1\s*=\s*'([0-9A-Fa-f]+)'/);
  if (!arg1Match) {
    console.log('WAF challenge: arg1 not found');
    return null;
  }
  const arg1 = arg1Match[1];
  console.log('WAF challenge detected, arg1 length:', arg1.length);

  // ACW WAF 挑战的解密逻辑：位置映射数组 + 固定密钥 XOR
  const m = [15, 35, 29, 24, 33, 16, 1, 38, 10, 9, 19, 31, 40, 27, 22, 23, 25, 13, 6, 11, 39, 18, 20, 8, 14, 21, 32, 26, 2, 30, 7, 4, 17, 5, 3, 28, 34, 37, 12, 36];
  const p = '3000176000856006061501533003690027800375';

  const q = [];
  for (let x = 0; x < arg1.length; x++) {
    const y = arg1[x];
    for (let z = 0; z < m.length; z++) {
      if (m[z] === x + 1) {
        q[z] = y;
      }
    }
  }
  const u = q.join('');

  let v = '';
  for (let x = 0; x < u.length && x < p.length; x += 2) {
    const a = parseInt(u.substring(x, x + 2), 16) ^ parseInt(p.substring(x, x + 2), 16);
    v += a.toString(16).padStart(2, '0');
  }

  console.log('WAF challenge solved');
  return v;
}

/**
 * 检测响应是否是 WAF 挑战页面
 */
function isWafChallenge(text) {
  return typeof text === 'string' && text.includes('acw_sc__v2') && text.includes('arg1');
}

function setWafCookie(url, cookieValue) {
  const expires = new Date(Date.now() + 3600000).toUTCString();
  cookieJar.setCookieSync(`acw_sc__v2=${cookieValue}; expires=${expires}; path=/`, url);
}

function readAll(stream) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    stream.on('data', (chunk) => chunks.push(chunk));
    stream.on('end', () => resolve(Buffer.concat(chunks)));
    stream.on('error', reject);
  });
}

async function bufferResponse(response) {
  const buffer = await readAll(response.stream);
  return { ...response, text: buffer.toString('utf8') };
}

/**
 * 打开上游请求。解析出响应头后立即 resolve，body 以流的形式暴露，支持真流式。
 */
function openUpstream(url, { method = 'POST', headers = {} } = {}, body = null) {
  return new Promise((resolve, reject) => {
    const urlObj = new URL(url);
    const isHttps = urlObj.protocol !== 'http:';
    const transport = isHttps ? https : http;
    const cookies = cookieJar.getCookieStringSync(url);

    const requestHeaders = {
      'Accept-Encoding': 'identity',
      ...headers,
      Host: urlObj.host,
    };
    if (cookies) {
      requestHeaders.Cookie = cookies;
    }

    const options = {
      hostname: urlObj.hostname,
      port: urlObj.port || (isHttps ? 443 : 80),
      path: `${urlObj.pathname}${urlObj.search}`,
      method,
      headers: requestHeaders,
    };

    if (DEBUG) {
      console.log(`[上游请求] ${method} ${url}`, JSON.stringify(redactHeaders(requestHeaders), null, 2));
    }

    const req = transport.request(options, (res) => {
      const setCookies = res.headers['set-cookie'];
      if (setCookies) {
        for (const cookie of setCookies) {
          try {
            cookieJar.setCookieSync(cookie, url);
          } catch (error) {
            console.log('Cookie parse error:', error.message);
          }
        }
      }

      let stream = res;
      const encoding = String(res.headers['content-encoding'] || '').toLowerCase();
      if (encoding === 'gzip') {
        stream = res.pipe(zlib.createGunzip());
      } else if (encoding === 'deflate') {
        stream = res.pipe(zlib.createInflate());
      } else if (encoding === 'br') {
        stream = res.pipe(zlib.createBrotliDecompress());
      }

      stream.on('error', reject);
      resolve({ status: res.statusCode || 502, headers: res.headers, stream });
    });

    req.setTimeout(UPSTREAM_TIMEOUT_MS, () => {
      const error = new Error(`上游请求超时（${UPSTREAM_TIMEOUT_MS}ms）`);
      error.statusCode = 504;
      req.destroy(error);
    });
    req.on('error', reject);

    if (body) {
      req.write(body);
    }
    req.end();
  });
}

/**
 * 带 WAF 处理的缓冲请求（用于非流式响应、models、count_tokens）
 */
async function requestBuffered(url, options, body, maxRetries = 3) {
  for (let attempt = 0; attempt < maxRetries; attempt++) {
    const response = await bufferResponse(await openUpstream(url, options, body));

    if ((response.status === 200 || response.status === 403) && isWafChallenge(response.text)) {
      console.log(`WAF challenge detected (attempt ${attempt + 1}/${maxRetries})`);
      const cookieValue = solveWafChallenge(response.text);
      if (!cookieValue) {
        return response;
      }
      setWafCookie(url, cookieValue);
      continue;
    }
    return response;
  }
  const error = new Error('WAF 挑战重试次数超限');
  error.statusCode = 503;
  throw error;
}

/**
 * 带 WAF 处理的流式请求。
 * 如果上游返回 HTML（WAF 页面），先缓冲并尝试重试；其余情况返回可读流。
 */
async function requestStream(url, options, body, maxRetries = 3) {
  for (let attempt = 0; attempt < maxRetries; attempt++) {
    const response = await openUpstream(url, options, body);
    const contentType = String(response.headers['content-type'] || '').toLowerCase();

    if (contentType.includes('text/html')) {
      const buffered = await bufferResponse(response);
      if ((response.status === 200 || response.status === 403) && isWafChallenge(buffered.text)) {
        console.log(`WAF challenge detected (attempt ${attempt + 1}/${maxRetries})`);
        const cookieValue = solveWafChallenge(buffered.text);
        if (cookieValue) {
          setWafCookie(url, cookieValue);
          continue;
        }
      }
      return buffered;
    }
    return response;
  }
  const error = new Error('WAF 挑战重试次数超限');
  error.statusCode = 503;
  throw error;
}

function supportsThinking(model) {
  if (typeof model !== 'string' || !model.startsWith('claude-')) return false;
  if (/haiku/.test(model)) return false;
  if (/claude-3-5-/.test(model)) return false;
  return true;
}

/**
 * 为 /v1/messages 构建发往上游的请求
 */
function buildMessagesRequest(apiKey, body, isStream, clientHeaders = {}) {
  const url = `${ANTHROPIC_BASE_URL}/v1/messages`;
  const model = body.model || '';

  if (!body.thinking && supportsThinking(model)) {
    body.thinking = { type: 'adaptive' };
  }
  if (!body.metadata) {
    body.metadata = { user_id: `user_${randomHex(64)}_account__session_${crypto.randomUUID()}` };
  }
  if (!body.max_tokens) {
    body.max_tokens = supportsThinking(model) ? 16000 : 8192;
  }
  body.stream = isStream;

  // 注入 Claude Code 系统提示（仅当客户端没有提供 system 时）
  if (!body.system) {
    body.system = [
      {
        type: 'text',
        text: 'You are Claude Code, Anthropic\'s official CLI for Claude.',
        cache_control: { type: 'ephemeral' },
      },
      {
        type: 'text',
        text: `You are an interactive CLI tool that helps users with software engineering tasks. Use the instructions below and the tools available to you to assist the user.

# Tone and style
- Only use emojis if the user explicitly requests it. Avoid using emojis in all communication unless asked.
- Your output will be displayed on a command line interface. Your responses should be short and concise.
- Output text to communicate with the user; all text you output outside of tool use is displayed to the user.

# Doing tasks
The user will primarily request you perform software engineering tasks. This includes solving bugs, adding new functionality, refactoring code, explaining code, and more.

<env>
Platform: ${process.platform}
Shell: bash
</env>`,
        cache_control: { type: 'ephemeral' },
      },
    ];
  }

  const bodyStr = JSON.stringify(body);
  const betaFlags = [...BASE_BETA_FLAGS];
  if (supportsThinking(model)) {
    betaFlags.push(ADAPTIVE_THINKING_BETA);
  }

  const headers = {};
  for (const [key, value] of Object.entries(clientHeaders)) {
    if (!SKIP_HEADERS.has(key.toLowerCase())) {
      headers[key] = value;
    }
  }

  // 统一覆盖关键头，并清掉客户端可能传入的大小写变体
  for (const key of Object.keys(headers)) {
    if (['content-type', 'accept', 'user-agent', 'content-length'].includes(key.toLowerCase())) {
      delete headers[key];
    }
  }

  headers['Content-Type'] = 'application/json';
  headers['Content-Length'] = Buffer.byteLength(bodyStr);
  headers['x-api-key'] = apiKey;
  headers.Accept = isStream ? 'text/event-stream' : 'application/json';
  headers['User-Agent'] = CLAUDE_CODE_UA;
  headers['anthropic-version'] = clientHeaders['anthropic-version'] || '2023-06-01';
  headers['anthropic-beta'] = clientHeaders['anthropic-beta'] || betaFlags.join(',');
  headers['x-app'] = clientHeaders['x-app'] || 'cli';
  headers['anthropic-dangerous-direct-browser-access'] = 'true';
  headers['claude-code-attribution-header'] = clientHeaders['claude-code-attribution-header'] || '0';
  headers['claude-code-disable-nonessential-traffic'] = '1';
  headers['x-stainless-lang'] = 'js';
  headers['x-stainless-package-version'] = '0.73.0';
  headers['x-stainless-os'] = 'Windows';
  headers['x-stainless-arch'] = 'x64';
  headers['x-stainless-runtime'] = 'node';
  headers['x-stainless-runtime-version'] = process.version;
  headers['x-stainless-retry-count'] = '0';
  headers['x-stainless-timeout'] = '600';
  headers['sec-fetch-mode'] = 'cors';
  headers['accept-language'] = clientHeaders['accept-language'] || '*';

  return { url, headers, bodyStr };
}

function buildMinimalHeaders(apiKey, accept = 'application/json') {
  return {
    'x-api-key': apiKey,
    'anthropic-version': '2023-06-01',
    'anthropic-beta': BASE_BETA_FLAGS.join(','),
    Accept: accept,
    'User-Agent': CLAUDE_CODE_UA,
  };
}

function errorPayload(type, message) {
  return { type: 'error', error: { type, message } };
}

function sendJson(res, statusCode, payload) {
  if (res.headersSent) return;
  res.writeHead(statusCode, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(payload));
}

/**
 * 非流式 /v1/messages
 */
async function handleMessagesNonStream(res, apiKey, body, clientHeaders) {
  const { url, headers, bodyStr } = buildMessagesRequest(apiKey, body, false, clientHeaders);
  const response = await requestBuffered(url, { method: 'POST', headers }, bodyStr);

  if (isWafChallenge(response.text)) {
    sendJson(res, 503, errorPayload('waf_error', 'Failed to bypass WAF protection. Please try again later.'));
    return;
  }

  const contentType = String(response.headers['content-type'] || 'application/json');
  if (!contentType.includes('application/json')) {
    console.error('Unexpected content type:', contentType);
    sendJson(res, 502, errorPayload('upstream_error', 'Unexpected response from upstream'));
    return;
  }

  res.writeHead(response.status, { 'Content-Type': 'application/json' });
  res.end(response.text);
}

/**
 * 流式 /v1/messages：上游 SSE 边收边转发
 */
async function handleMessagesStream(res, apiKey, body, clientHeaders) {
  const { url, headers, bodyStr } = buildMessagesRequest(apiKey, body, true, clientHeaders);
  const response = await requestStream(url, { method: 'POST', headers }, bodyStr);

  // HTML（或已缓冲）响应：直接返回错误，不进入流式
  if (response.text !== undefined) {
    if (isWafChallenge(response.text)) {
      sendJson(res, 503, errorPayload('waf_error', 'Failed to bypass WAF protection. Please try again later.'));
      return;
    }
    sendJson(res, 502, errorPayload('upstream_error', 'Unexpected HTML response from upstream'));
    return;
  }

  const contentType = String(response.headers['content-type'] || '');

  // 非 SSE（例如 4xx JSON）先读完整包，保留上游状态码
  if (response.status !== 200 || !contentType.includes('text/event-stream')) {
    const buffer = await readAll(response.stream);
    const text = buffer.toString('utf8');
    if (contentType.includes('application/json') || text.trim().startsWith('{')) {
      res.writeHead(response.status, { 'Content-Type': 'application/json' });
      res.end(text);
      return;
    }
    sendJson(res, response.status >= 400 ? response.status : 502, errorPayload('upstream_error', 'Unexpected response from upstream'));
    return;
  }

  res.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-cache',
    Connection: 'keep-alive',
    'X-Accel-Buffering': 'no',
  });

  const upstream = response.stream;
  res.on('close', () => {
    if (!res.writableEnded) {
      upstream.destroy();
    }
  });
  upstream.on('error', (error) => {
    console.error('上游流错误:', error.message);
    if (!res.writableEnded) {
      res.write(`event: error\ndata: ${JSON.stringify(errorPayload('api_error', error.message))}\n\n`);
      res.end();
    }
  });
  upstream.pipe(res);
}

async function handleMessages(req, res, body) {
  const apiKey = extractApiKey(req.headers);
  if (!apiKey) {
    sendJson(res, 401, errorPayload('authentication_error', 'API key required'));
    return;
  }
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    sendJson(res, 400, errorPayload('invalid_request_error', '请求体必须是 JSON 对象'));
    return;
  }

  const isStream = body.stream === true;
  console.log(`[${new Date().toISOString()}] ${body.model || 'unknown'} stream=${isStream} key=${maskSecret(apiKey)}`);

  try {
    if (isStream) {
      await handleMessagesStream(res, apiKey, body, req.headers);
    } else {
      await handleMessagesNonStream(res, apiKey, body, req.headers);
    }
  } catch (error) {
    console.error('API Error:', error.message);
    sendJson(res, error.statusCode || 502, errorPayload(error.type || 'api_error', error.message));
  }
}

/**
 * GET /v1/models：透传上游模型列表
 */
async function handleModels(req, res) {
  const apiKey = extractApiKey(req.headers);
  if (!apiKey) {
    sendJson(res, 401, errorPayload('authentication_error', 'API key required'));
    return;
  }
  try {
    const url = `${ANTHROPIC_BASE_URL}/v1/models`;
    const response = await requestBuffered(url, { method: 'GET', headers: buildMinimalHeaders(apiKey) }, null);
    if (isWafChallenge(response.text)) {
      sendJson(res, 503, errorPayload('waf_error', 'Failed to bypass WAF protection.'));
      return;
    }
    res.writeHead(response.status, { 'Content-Type': 'application/json' });
    res.end(response.text);
  } catch (error) {
    sendJson(res, error.statusCode || 502, errorPayload('api_error', error.message));
  }
}

/**
 * 粗略估算 token 数：上游未实现 count_tokens 时的兜底。
 * 英文约 4 字符/token，中日韩约 1 字符/token。
 */
function estimateTokens(value) {
  if (value === null || value === undefined) return 0;
  if (typeof value === 'string') {
    const cjk = (value.match(/[\u3400-\u9FFF\u3040-\u30FF\uAC00-\uD7AF]/g) || []).length;
    const rest = value.length - cjk;
    return Math.ceil(cjk + rest / 4);
  }
  if (Array.isArray(value)) {
    return value.reduce((total, item) => total + estimateTokens(item), 0);
  }
  if (typeof value === 'object') {
    let total = 0;
    for (const [key, item] of Object.entries(value)) {
      total += estimateTokens(key);
      total += estimateTokens(item);
    }
    return total;
  }
  return Math.ceil(String(value).length / 4);
}

function estimateRequestTokens(rawBody) {
  try {
    const body = JSON.parse(rawBody);
    return estimateTokens(body);
  } catch {
    return estimateTokens(rawBody);
  }
}

/**
 * POST /v1/messages/count_tokens：优先透传上游，上游不支持时本地估算
 */
async function handleCountTokens(req, res, rawBody) {
  const apiKey = extractApiKey(req.headers);
  if (!apiKey) {
    sendJson(res, 401, errorPayload('authentication_error', 'API key required'));
    return;
  }
  const sendEstimate = (reason) => {
    const inputTokens = estimateRequestTokens(rawBody);
    console.log(`count_tokens 使用本地估算（${reason}）`);
    res.writeHead(200, {
      'Content-Type': 'application/json',
      'x-token-count': 'estimated',
      'x-token-count-reason': reason,
    });
    res.end(JSON.stringify({ input_tokens: inputTokens, estimated: true }));
  };

  try {
    const url = `${ANTHROPIC_BASE_URL}/v1/messages/count_tokens`;
    const headers = buildMinimalHeaders(apiKey);
    headers['Content-Type'] = 'application/json';
    headers['Content-Length'] = Buffer.byteLength(rawBody);
    const response = await requestBuffered(url, { method: 'POST', headers }, rawBody);

    if (isWafChallenge(response.text)) {
      sendEstimate('waf');
      return;
    }
    // 上游（new-api 系）未实现 count_tokens 时返回 404/405，部分中转还会直接断连
    if (response.status === 404 || response.status === 405) {
      sendEstimate('upstream_not_supported');
      return;
    }
    // 上游返回非 JSON（例如网关错误页）时同样兜底
    if (response.status !== 200) {
      sendEstimate(`upstream_${response.status}`);
      return;
    }
    try {
      JSON.parse(response.text);
    } catch {
      sendEstimate('upstream_not_json');
      return;
    }

    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(response.text);
  } catch (error) {
    // 上游断开连接、超时等：count_tokens 属于辅助接口，失败时降级为估算而不是让客户端报错
    sendEstimate(error.statusCode === 504 ? 'upstream_timeout' : 'upstream_error');
  }
}

function handleHealth(res) {
  res.writeHead(200, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify({
    status: 'ok',
    mode: 'node-proxy-waf-bypass',
    upstream: ANTHROPIC_BASE_URL,
    cookies: cookieJar.getCookieStringSync(ANTHROPIC_BASE_URL) ? 'present' : 'none',
    streaming: true,
  }));
}

const server = http.createServer(async (req, res) => {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization, x-api-key, anthropic-version, anthropic-beta, claude-code-attribution-header, claude-code-disable-nonessential-traffic');

  if (req.method === 'OPTIONS') {
    res.writeHead(204);
    res.end();
    return;
  }

  const url = new URL(req.url, `http://localhost:${PORT}`);

  try {
    if (url.pathname === '/v1/messages' && req.method === 'POST') {
      await handleMessages(req, res, await parseBody(req));
    } else if (url.pathname === '/v1/messages/count_tokens' && req.method === 'POST') {
      await handleCountTokens(req, res, await readRequestBody(req));
    } else if (url.pathname === '/v1/models' && req.method === 'GET') {
      await handleModels(req, res);
    } else if (url.pathname === '/health' && req.method === 'GET') {
      handleHealth(res);
    } else if (url.pathname === '/' && req.method === 'GET') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({
        service: 'AnyRouter Node.js Proxy',
        mode: 'waf-bypass',
        upstream: ANTHROPIC_BASE_URL,
        description: 'Native Node.js proxy with WAF solver and real SSE streaming',
      }));
    } else {
      res.writeHead(404, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: 'Not Found' }));
    }
  } catch (error) {
    console.error('Server Error:', error.message);
    if (!res.headersSent) {
      res.writeHead(error.statusCode || 500, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(error.statusCode === 413 ? errorPayload('invalid_request_error', error.message) : { error: error.message }));
    } else {
      res.end();
    }
  }
});

server.listen(PORT, HOST, () => {
  console.log(`
============================================================
      AnyRouter Node.js Proxy (WAF Bypass Mode)
============================================================
  监听地址: http://${HOST}:${PORT}
  上游服务: ${ANTHROPIC_BASE_URL}
  流式转发: 已启用
  上游超时: ${UPSTREAM_TIMEOUT_MS}ms
------------------------------------------------------------
  POST /v1/messages              - Anthropic Messages API
  POST /v1/messages/count_tokens - Token 计数
  GET  /v1/models                - 模型列表
  GET  /health                   - 健康检查
============================================================
`);
});
