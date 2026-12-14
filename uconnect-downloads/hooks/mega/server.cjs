'use strict';

const { timingSafeEqual } = require('node:crypto');
const http = require('node:http');
const { Readable } = require('node:stream');
const { pipeline } = require('node:stream/promises');
const { API, File } = require('megajs');

const secret = Buffer.from(`Bearer ${process.env.UCONNECT_MEGA_KEY || ''}`);
if (secret.length < 23) throw Error('A UConnect application key is required');

const MAX_BYTES = 32 * 1024 ** 3;
const publicFile = /^https:\/\/(?:www\.)?mega\.(?:nz|co\.nz|io)(?::443)?(?:\/file\/([\w-]{8})#([\w-]{43})|\/#\!([\w-]{8})\!([\w-]{43}))$/;

async function serve(request, response) {
  const authorization = Buffer.from(request.headers.authorization || '');
  if (authorization.length !== secret.length || !timingSafeEqual(authorization, secret)) {
    response.writeHead(401).end();
    return;
  }
  if (request.method !== 'POST' || request.url !== '/transfer') {
    response.writeHead(404).end();
    return;
  }

  const controller = new AbortController();
  response.once('close', () => controller.abort());
  try {
    let body = '';
    for await (const chunk of request) {
      body += chunk.toString('utf8');
      if (body.length > 1024) throw Error('Invalid request');
    }
    const link = publicFile.exec(JSON.parse(body).url);
    if (!link) throw Error('Invalid public MEGA file link');
    const [, handle, key, legacyHandle, legacyKey] = link;
    const file = File.fromURL(`https://mega.nz/file/${handle || legacyHandle}#${key || legacyKey}`);
    file.api = new API();
    file.api.fetch = (input, options) => {
      const target = new URL(input);
      const host = target.hostname;
      if (target.protocol !== 'https:' || target.port || target.username || target.password ||
          !/(?:^|\.)mega\.(?:nz|co\.nz)$/.test(host)) throw Error('Unexpected MEGA endpoint');
      const metadata = options?.method === 'POST';
      const requestSignals = [controller.signal];
      if (options?.signal) requestSignals.push(options.signal);
      if (metadata) requestSignals.push(AbortSignal.timeout(60000));
      return fetch(target, {
        ...options,
        redirect: 'error',
        signal: AbortSignal.any(requestSignals),
      }).then(async result => {
        if (result.headers.has('x-hashcash') || result.headers.get('cf-mitigated') === 'challenge') {
          await result.body?.cancel();
          throw Error('Complete the verification in the browser');
        }
        if (metadata || !result.body) return result;
        return { status: result.status, headers: result.headers, body: Readable.fromWeb(result.body) };
      });
    };
    await file.loadAttributes();
    if (!Number.isSafeInteger(file.size) || file.size < 0 || file.size > MAX_BYTES || !file.name) {
      response.writeHead(413).end();
      return;
    }
    const name = encodeURIComponent(file.name).replace(/['()*]/g, character => `%${character.charCodeAt(0).toString(16)}`);
    const stream = file.download({forceHttps: true, maxConnections: 1});
    const chunks = stream[Symbol.asyncIterator]();
    const first = await chunks.next();
    // Let HTTP finish the chunked body only once MEGAJS validates the file integrity.
    response.writeHead(200, {
      'Content-Type': 'application/octet-stream',
      'Content-Disposition': `attachment; filename*=UTF-8''${name}`,
      'X-UConnect-File-Size': file.size,
    });
    await pipeline(Readable.from((async function* () {
      if (!first.done) yield first.value;
      yield* chunks;
    })()), response);
  } catch {
    if (response.destroyed) return;
    if (response.headersSent) response.destroy();
    else response.writeHead(422).end();
  }
}

http.createServer(serve).listen(8780, '0.0.0.0');
