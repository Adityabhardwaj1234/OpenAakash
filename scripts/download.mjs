#!/usr/bin/env node
/**
 * download.mjs — clone one chapter's videos + ebooks at maximum resolution.
 *
 * Output layout (per your spec):
 *   <package-dir>/<subject>/videos/ch<NN>-<chapter-slug>/<seq>-<title>.mp4
 *   <package-dir>/<subject>/ebooks/ch<NN>-<chapter-slug>/<seq>-<title>.pdf
 *   <package-dir>/<subject>/videos/ch<NN>-<chapter-slug>/manifest.json
 *
 * package-dir comes from config/packages.json, e.g. 67 -> "9-basic".
 *
 * Videos: master playlist is parsed and the highest RESOLUTION is chosen
 * (720p is the CDN ceiling); AES-128 key is pulled from keygen.aakash.ac.in the
 * same way the player does, then ffmpeg joins/decrypts/remuxes to MP4.
 * Ebooks: taken as native PDFs from CloudFront (no re-render, max fidelity).
 *
 * Resumable: a finished file is skipped unless --force. Interrupted work leaves
 * `.part` files that are replaced on the next run.
 *
 * Usage:
 *   node scripts/download.mjs --package 67 --subject physics --chapter 4
 *   node scripts/download.mjs --package 9-basic --subject physics --chapter "Sound Waves"
 *   node scripts/download.mjs --package 67 --subject physics --chapter 4 --kind ebook
 *   node scripts/download.mjs --package 67 --subject physics --chapter 4 --dry-run
 *   node scripts/download.mjs --package 67 --subject physics --all-chapters
 *
 * Options: --max-height N (cap, default = best offered) --parallel N (videos at
 * once, default 2) --force --kind video,ebook --headful
 */
import { spawn, spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import ffmpegPath from 'ffmpeg-static';

import { createClient } from './lib/lms-api.mjs';
import { listVariants, fetchVariant, remuxArgs } from './lib/hls.mjs';
import { P, ensureDir, writeJson, logger, slug, pad2, humanSize, nowIso, readJson, subjectDirMap } from './lib/util.mjs';

const argv = process.argv.slice(2);
const has = (f) => argv.includes(f);
const val = (f, d) => { const i = argv.indexOf(f); return i >= 0 ? argv[i + 1] : d; };

const pkgArg = val('--package', '67');
const subjectArg = val('--subject', 'physics');
const chapterArg = val('--chapter', null);
const kinds = new Set((val('--kind', 'video,ebook')).split(',').map(s => s.trim()));
const maxHeight = Number(val('--max-height', '0')) || 0;
const parallel = Math.max(1, Number(val('--parallel', '2')) || 2);
const force = has('--force');
const dryRun = has('--dry-run');
const allChapters = has('--all-chapters');
const assetFilter = val('--asset', null);

const log = logger('download', P('logs', 'download.log'));
const tmpRoot = ensureDir(P('.tmp'));

const CONFIG = readJson(P('config', 'packages.json'), []) ?? [];
const pkgDirFor = (id) => CONFIG.find(p => String(p.id) === String(id))?.dir ?? `package-${id}`;

const sha256 = (file) => new Promise((res, rej) => {
  const h = crypto.createHash('sha256');
  fs.createReadStream(file).on('data', d => h.update(d)).on('end', () => res(h.digest('hex'))).on('error', rej);
});

/**
 * Read container metadata without decoding (ffmpeg prints it and exits non-zero,
 * which is expected, so stderr is parsed rather than the exit code).
 */
function probeMedia(file) {
  const r = spawnSync(ffmpegPath, ['-hide_banner', '-i', file], { encoding: 'utf8' });
  const txt = r.stderr || '';
  const d = /Duration: (\d+):(\d+):(\d+(?:\.\d+)?)/.exec(txt);
  const v = /Video: [^\n]*?(\d{2,4})x(\d{2,4})/.exec(txt);
  return {
    seconds: d ? Number(d[1]) * 3600 + Number(d[2]) * 60 + parseFloat(d[3]) : null,
    resolution: v ? `${v[1]}x${v[2]}` : null,
  };
}

function run(cmd, args) {
  return new Promise((res, rej) => {
    const p = spawn(cmd, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let err = '';
    p.stderr.on('data', d => { err += d.toString(); });
    p.on('close', code => code === 0 ? res() : rej(new Error(`${path.basename(cmd)} exited ${code}: ${err.slice(-500)}`)));
    p.on('error', rej);
  });
}

const safeName = (s, max = 80) => {
  const base = slug(s, max);
  return base || 'item';
};

/**
 * Aakash eBooks are Standard-handler RC4-40 PDFs whose per-file open password
 * is the asset's base64 `license` field. pikepdf strips the encryption in place.
 */
async function unlockPdfs(jobs) {
  if (!jobs.length) return [];
  return new Promise((resolve) => {
    const p = spawn('python', [P('scripts', 'pdf-unlock.py'), JSON.stringify(jobs)], { stdio: ['ignore', 'pipe', 'inherit'] });
    let out = '';
    p.stdout.on('data', d => { out += d.toString(); });
    p.on('close', () => { try { resolve(JSON.parse(out)); } catch { resolve([]); } });
    p.on('error', e => { log('pdf-unlock spawn error:', e.message); resolve([]); });
  });
}

// ------------------------------------------------------------------ resolve --
const client = await createClient({ headless: !has('--headful') });

const packages = (await client.listPackages()).data.packages;
const pkg = packages.find(p => String(p.id) === String(pkgArg))
  ?? packages.find(p => pkgDirFor(p.id).toLowerCase() === String(pkgArg).toLowerCase());
if (!pkg) {
  console.error(`package "${pkgArg}" not found. Available: ${packages.map(p => `${p.id}=${p.title}`).join(' | ')}`);
  process.exit(1);
}
const pkgDir = pkgDirFor(pkg.id);

// Subjects already ride along with the package payload (no extra call needed;
// the /subject/ endpoint requires a course_id, which only exists per subject).
// A subject slug can repeat inside olympiad packages (NSEJS / INJSO / RMO),
// so folder names come from the shared rule in util.subjectDirMap.
const subjectDirs = subjectDirMap(pkg.courses);
const matched = pkg.courses.filter(s =>
  s.slug === subjectArg ||
  subjectDirs.get(s.id) === subjectArg ||
  s.subject_name.toLowerCase() === subjectArg.toLowerCase());
if (!matched.length) {
  console.error(`subject "${subjectArg}" not in package ${pkg.id}. Available: ${[...subjectDirs.values()].join(', ')}`);
  process.exit(1);
}

// Resolve chapters once per matched course, keeping only the ones requested.
const work = [];
for (const subject of matched) {
  const dir = subjectDirs.get(subject.id);
  const chapters = (await client.listSubjects(pkg.id, subject.id)).data.chapters;
  const targets = allChapters ? chapters : chapters.filter(c =>
    String(c.id) === String(chapterArg) ||
    String(c.sequence) === String(chapterArg) ||
    c.name.toLowerCase().includes(String(chapterArg ?? '').toLowerCase()));
  if (!targets.length) {
    if (matched.length === 1) {
      console.error(`chapter "${chapterArg}" not found in ${dir}. Available:\n` + chapters.map(c => `  ${c.sequence}. ${c.name} (id ${c.id})`).join('\n'));
      process.exit(1);
    }
    log(`  (no match for chapter "${chapterArg}" in ${dir})`);
    continue;
  }
  work.push({ subject, dir, targets });
}
if (!work.length) { console.error('no chapter matched in any course'); process.exit(1); }

log(`package ${pkg.id} "${pkg.title}" -> ${pkgDir}/ ; ${work.map(w => `${w.dir}[${w.targets.map(c => c.id).join(',')}]`).join(' ')}`);

const summary = { at: nowIso(), package: pkg.id, packageDir: pkgDir, courses: [], chapters: [], totals: { files: 0, bytes: 0, failed: 0 } };

for (const { subject, dir: subjectDir, targets } of work) {
summary.courses.push({ id: subject.id, name: subject.name, dir: subjectDir });
for (const chapter of targets) {
  const chDir = pad2(chapter.sequence);
  const chSlug = `ch${chDir}-${slug(chapter.name, 60)}`;
  const dirs = {
    video: P(pkgDir, subjectDir, 'videos', chSlug),
    ebook: P(pkgDir, subjectDir, 'ebooks', chSlug),
  };
  if (!dryRun) { ensureDir(dirs.video); ensureDir(dirs.ebook); }

  log(`\n=== ${pkgDir}/${subjectDir} :: Ch ${chDir} ${chapter.name} (id ${chapter.id}) ===`);
  const assets = (await client.chapterAssets(pkg.id, subject.id, chapter.id)).data.chapter.assets;
  if (assetFilter) {
    for (const k of ['videos', 'ebooks']) {
      if (assets[k]) assets[k] = assets[k].filter(a => String(a.id) === String(assetFilter));
    }
  }
  const manifest = { chapter: { id: chapter.id, sequence: chapter.sequence, name: chapter.name }, package: pkg.id, subject: subjectDir, at: nowIso(), videos: [], ebooks: [] };

  // ---------------------------------------------------------------- ebooks --
  if (kinds.has('ebook')) {
    const pendingUnlock = [];
    for (const [i, eb] of (assets.ebooks ?? []).entries()) {
      const name = `${pad2(eb.sequence || i + 1)}-${safeName(eb.title)}.pdf`;
      const target = path.join(dirs.ebook, name);
      const exists = !force && fs.existsSync(target) && fs.statSync(target).size > 1024;
      try {
        // The descriptor is needed even when the file exists: it carries the
        // per-file PDF password (`license`) and lets us re-verify the source.
        const meta = (await client.ebookAsset(pkg.id, subject.id, chapter.id, eb.id)).data;
        if (!meta?.url) throw new Error('no url in ebook descriptor');
        const password = meta.license ? Buffer.from(meta.license, 'base64').toString('utf8') : null;

        if (exists) {
          log(`  = ebook ${name} (exists)`);
          pendingUnlock.push({ file: target, password });
          manifest.ebooks.push({
            id: eb.id, title: eb.title, pages: eb.total_duration, file: path.relative(P(), target),
            bytes: fs.statSync(target).size, password, skipped: true, source: meta.url,
          });
          continue;
        }
        if (dryRun) {
          log(`  + ebook ${name}`);
          manifest.ebooks.push({ id: eb.id, title: eb.title, file: path.relative(P(), target), dryRun: true, url: meta.url, password });
          continue;
        }
        const buf = await client.getBuf(meta.url, {}, { retries: 6, timeout: 300000 });
        if (!buf?.length) throw new Error('empty pdf body');
        const part = target + '.part';
        fs.writeFileSync(part, buf);
        fs.renameSync(part, target);
        summary.totals.files++; summary.totals.bytes += buf.length;
        log(`  + ebook ${name} ${humanSize(buf.length)} (${eb.total_duration} pages)`);
        pendingUnlock.push({ file: target, password });
        manifest.ebooks.push({
          id: eb.id, title: eb.title, pages: eb.total_duration, file: path.relative(P(), target),
          bytes: buf.length, password, encryption: 'Standard R3 / 40-bit RC4', source: meta.url,
        });
      } catch (e) {
        summary.totals.failed++;
        log(`  ! ebook ${eb.id} FAILED: ${e.message}`);
        manifest.ebooks.push({ id: eb.id, title: eb.title, error: e.message });
      }
    }

    // Strip the RC4 layer so the PDFs open in any reader without a prompt.
    if (!dryRun && pendingUnlock.length && !has('--keep-locked')) {
      const results = await unlockPdfs(pendingUnlock);
      for (const r of results) {
        const entry = manifest.ebooks.find(e => e.file === path.relative(P(), r.file));
        if (entry) { entry.decrypted = !!r.ok; entry.pages = r.pages ?? entry.pages; if (!r.ok) entry.unlockError = r.error; }
        log(r.ok ? `  * unlocked ${path.basename(r.file)}` : `  ! unlock failed ${path.basename(r.file)}: ${r.error}`);
      }
      const pwLines = manifest.ebooks.filter(e => e.password)
        .map(e => `${path.basename(e.file)}\t${e.password}`);
      if (pwLines.length) {
        fs.writeFileSync(path.join(dirs.ebook, 'PASSWORDS.txt'),
          `# Aakash eBook PDFs are Standard-handler RC4-40 encrypted.\n` +
          `# The per-file open password is the base64-decoded \`license\` field of the\n` +
          `# asset descriptor. Files here have been decrypted in place; originals are\n` +
          `# re-fetchable, and these passwords still open a fresh download.\n\n` +
          pwLines.join('\n') + '\n');
      }
    }
  }

  // ---------------------------------------------------------------- videos --
  if (kinds.has('video')) {
    const downloadVideo = async (vid) => {
      const name = `${pad2(vid.sequence || 0)}-${safeName(vid.title)}.mp4`;
      const target = path.join(dirs.video, name);
      if (!force && fs.existsSync(target) && fs.statSync(target).size > 65536) {
        // Keep the manifest schema identical whether the file was fetched now or
        // earlier: metadata comes from the API, resolution from the container.
        const bytes = fs.statSync(target).size;
        const probe = probeMedia(target);
        log(`  = video ${name} (exists)`);
        manifest.videos.push({
          id: vid.id, title: vid.title, tag: vid.tag, duration: vid.total_duration,
          file: path.relative(P(), target), bytes, sha256: await sha256(target),
          resolution: probe.resolution, containerSeconds: probe.seconds,
          skipped: true, source: 'CDN HLS (previously fetched)',
        });
        summary.totals.bytes += 0;
        return;
      }
      // Fresh playback descriptor + key (the JWT lives 5 minutes).
      const meta = (await client.videoAsset(pkg.id, subject.id, chapter.id, vid.id)).data;
      const variants = await listVariants(client, meta.hls);
      const chosen = maxHeight ? variants.find(v => v.height <= maxHeight) ?? variants.at(-1) : variants[0];

      if (dryRun) {
        log(`  + video ${name} ${vid.total_duration}s best=${chosen.height}p all=${variants.map(v => v.height + 'p').join('/')}`);
        manifest.videos.push({ id: vid.id, title: vid.title, file: path.relative(P(), target), duration: vid.total_duration, best: `${chosen.width}x${chosen.height}`, variants: variants.map(v => `${v.width}x${v.height}`), dryRun: true });
        return;
      }

      const bound = Object.create(client);
      bound.licenseKeyFor = () => client.licenseKey(vid.id, meta.auth_token);
      const wd = ensureDir(path.join(tmpRoot, `v${vid.id}`));
      try {
        const got = await fetchVariant(bound, chosen.url, wd, { concurrency: 8 });
        const part = target + '.part';
        await run(ffmpegPath, remuxArgs(got.playlistPath, part));
        fs.renameSync(part, target);
        const bytes = fs.statSync(target).size;
        summary.totals.files++; summary.totals.bytes += bytes;
        log(`  + video ${name} ${humanSize(bytes)} ${chosen.width}x${chosen.height} (${got.segments} segs)`);
        manifest.videos.push({
          id: vid.id, title: vid.title, tag: vid.tag, duration: vid.total_duration,
          file: path.relative(P(), target), bytes, sha256: await sha256(target),
          resolution: `${chosen.width}x${chosen.height}`, bandwidth: chosen.bandwidth,
          variants: variants.map(v => `${v.width}x${v.height}`), source: meta.hls,
        });
      } finally {
        if (!force) fs.rmSync(wd, { recursive: true, force: true });
      }
    };
    const queue = [...assets.videos];
    await Promise.all(Array.from({ length: Math.min(parallel, queue.length || 1) }, async () => {
      for (;;) {
        const vid = queue.shift();
        if (!vid) return;
        try { await downloadVideo(vid); } catch (e) { summary.totals.failed++; log(`  ! video ${vid.id} FAILED: ${e.message}`); manifest.videos.push({ id: vid.id, title: vid.title, error: e.message }); }
      }
    }));
  }

  if (!dryRun) {
    writeJson(path.join(dirs.video, 'manifest.json'), manifest);
    writeJson(path.join(dirs.ebook, 'manifest.json'), manifest);
  }
  summary.chapters.push({ id: chapter.id, sequence: chapter.sequence, name: chapter.name, course: subjectDir, videos: manifest.videos.length, ebooks: manifest.ebooks.length });
}
}

if (!dryRun) writeJson(P('data', 'download-summary.json'), summary);
log(`\nDONE files=${summary.totals.files} bytes=${humanSize(summary.totals.bytes)} failed=${summary.totals.failed}`);
await client.close();
process.exit(summary.totals.failed ? 1 : 0);
