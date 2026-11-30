/**
 * lib/hls.mjs — resolve and download AES-128 HLS the way the player does.
 *
 * Observed delivery:
 *   master.m3u8 -> 240p / 480p / 720p variants (720p is the ceiling the CDN offers)
 *   variant.m3u8 -> #EXT-X-KEY:METHOD=AES-128,URI="https://keygen.aakash.ac.in/getLicense",IV=0x..
 *   segments are public .ts files; only the key endpoint is authorised.
 *
 * We pick the highest resolution, fetch each distinct key once, download every
 * segment, rewrite the playlist to point at local files, and let ffmpeg join +
 * decrypt + remux to MP4 in a single pass.
 */
import fs from 'node:fs';
import path from 'node:path';
import { ensureDir } from './util.mjs';

const PARSE_RES = /RESOLUTION=(\d+)x(\d+)/;

/** Fetch the master playlist and return variants sorted best-first. */
export async function listVariants(client, masterUrl) {
  const text = await client.getText(masterUrl);
  if (!text.trim().startsWith('#EXTM3U')) throw new Error('not an HLS master playlist');
  const lines = text.split(/\r?\n/);
  const variants = [];
  for (let i = 0; i < lines.length; i++) {
    const m = PARSE_RES.exec(lines[i]);
    if (!m) continue;
    const uri = lines.slice(i + 1).find(l => l && !l.startsWith('#'));
    if (!uri) continue;
    variants.push({
      width: Number(m[1]), height: Number(m[2]),
      bandwidth: Number(/BANDWIDTH=(\d+)/.exec(lines[i])?.[1] ?? 0),
      url: new URL(uri, masterUrl).toString(),
    });
  }
  if (!variants.length) throw new Error('no variants in master playlist');
  return variants.sort((a, b) => b.height * b.width - a.height * a.width || b.bandwidth - a.bandwidth);
}

/**
 * Download an HLS variant to `workDir`, decrypting via a local key file.
 * @returns {Promise<{playlistPath:string, keyFile:string, segments:number, bytes:number, variant:object}>}
 */
export async function fetchVariant(client, variantUrl, workDir, { concurrency = 8, onProgress } = {}) {
  ensureDir(workDir);
  const text = await client.getText(variantUrl);
  const lines = text.split(/\r?\n/);

  // Collect keys; the key URI is the same for all, the IV varies.
  const keyLines = [...new Set(lines.filter(l => l.startsWith('#EXT-X-KEY')))]
    .filter(l => !/METHOD=NONE/i.test(l));
  const keyFiles = new Map();
  for (const line of keyLines) {
    const uri = /URI="([^"]+)"/.exec(line)?.[1];
    const iv = /IV=0x([0-9a-fA-F]+)/.exec(line)?.[1];
    if (!uri) continue;
    const id = iv ?? 'plain';
    if (keyFiles.has(id)) continue;
    const key = await client.licenseKeyFor(uri);       // bound by downloader
    const file = path.join(workDir, `key_${id}.key`);
    fs.writeFileSync(file, key);
    keyFiles.set(id, { file, uri });
  }

  const out = [];
  const segUrls = [];
  for (const line of lines) {
    if (!line) continue;
    if (line.startsWith('#EXT-X-KEY')) {
      const uri = /URI="([^"]+)"/.exec(line)?.[1];
      const iv = /IV=0x([0-9a-fA-F]+)/.exec(line)?.[1];
      const k = keyFiles.get(iv ?? 'plain');
      out.push(k ? line.replace(/URI="[^"]+"/, `URI="${path.basename(k.file)}"`) : line);
      continue;
    }
    if (line.startsWith('#')) { out.push(line); continue; }
    const abs = new URL(line, variantUrl).toString();
    const name = path.basename(new URL(abs).pathname) || `seg_${segUrls.length}.ts`;
    segUrls.push({ url: abs, name });
    out.push(name);
  }

  const playlistPath = path.join(workDir, 'local.m3u8');
  fs.writeFileSync(playlistPath, out.join('\n'));

  // Parallel segment fetch.
  let done = 0, bytes = 0;
  const queue = [...segUrls];
  await Promise.all(Array.from({ length: Math.min(concurrency, queue.length || 1) }, async () => {
    for (;;) {
      const item = queue.shift();
      if (!item) return;
      const target = path.join(workDir, item.name);
      const buf = await client.getBuf(item.url, {}, { retries: 6 });
      if (!buf) throw new Error(`segment 404: ${item.url}`);
      fs.writeFileSync(target, buf);
      bytes += buf.length;
      done++;
      onProgress?.({ done, total: segUrls.length, bytes });
    }
  }));

  return { playlistPath, keyFile: [...keyFiles.values()][0]?.file ?? null, segments: segUrls.length, bytes };
}

/** Remux a downloaded local playlist into MP4 (stream copy). */
export function remuxArgs(playlistPath, outPath) {
  return [
    '-hide_banner', '-loglevel', 'error', '-y',
    '-allowed_extensions', 'ALL',
    '-protocol_whitelist', 'file,crypto,data',
    '-i', playlistPath,
    '-c', 'copy', '-bsf:a', 'aac_adtstoasc',
    '-movflags', '+faststart',
    '-f', 'mp4',
    outPath,
  ];
}
