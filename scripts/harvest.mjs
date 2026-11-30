#!/usr/bin/env node
/**
 * harvest.mjs — build the full content catalogue (no media downloaded).
 *
 * Walks every package -> subject -> chapter -> asset list through the API and
 * writes data/catalog.json. This is the map used to plan a full clone: how many
 * videos/ebooks exist per chapter, their ids, durations, and the folder each one
 * will land in.
 *
 * Usage:
 *   node scripts/harvest.mjs                 # all packages in config/packages.json
 *   node scripts/harvest.mjs --package 67    # one package
 *   node scripts/harvest.mjs --summary       # compact table instead of json
 */
import fs from 'node:fs';
import { createClient } from './lib/lms-api.mjs';
import { P, writeJson, readJson, nowIso, logger, slug } from './lib/util.mjs';

const argv = process.argv.slice(2);
const val = (f, d) => { const i = argv.indexOf(f); return i >= 0 ? argv[i + 1] : d; };
const only = val('--package', null);
const summaryOnly = argv.includes('--summary');

const log = logger('harvest', P('logs', 'harvest.log'));
const CONFIG = readJson(P('config', 'packages.json'), []) ?? [];
const dirFor = (id) => CONFIG.find(p => String(p.id) === String(id))?.dir ?? `package-${id}`;

const client = await createClient({ headless: true });
const packages = (await client.listPackages()).data.packages;
const wanted = only ? packages.filter(p => String(p.id) === String(only)) : packages;

const catalog = { at: nowIso(), packages: [] };

for (const pkg of wanted) {
  const p = { id: pkg.id, dir: dirFor(pkg.id), title: pkg.title, class: pkg.class, stream: pkg.stream, subjects: [] };
  log(`package ${pkg.id} ${pkg.title}`);
  for (const s of pkg.courses) {
    const chapters = (await client.listSubjects(pkg.id, s.id)).data.chapters;
    const subj = { id: s.id, slug: s.slug, name: s.subject_name, chapters: [] };
    for (const c of chapters) {
      const assets = (await client.chapterAssets(pkg.id, s.id, c.id)).data.chapter.assets;
      subj.chapters.push({
        id: c.id, sequence: c.sequence, name: c.name,
        dir: `ch${String(c.sequence).padStart(2, '0')}-${slug(c.name, 60)}`,
        videos: (assets.videos ?? []).map(v => ({ id: v.id, seq: v.sequence, title: v.title, tag: v.tag, seconds: v.total_duration })),
        ebooks: (assets.ebooks ?? []).map(e => ({ id: e.id, seq: e.sequence, title: e.title, tag: e.tag, pages: e.total_duration })),
        practice: (assets.practice ?? []).length,
      });
    }
    p.subjects.push(subj);
  }
  catalog.packages.push(p);
}

writeJson(P('data', 'catalog.json'), catalog);

if (summaryOnly) {
  for (const p of catalog.packages) {
    for (const s of p.subjects) {
      const v = s.chapters.reduce((n, c) => n + c.videos.length, 0);
      const e = s.chapters.reduce((n, c) => n + c.ebooks.length, 0);
      const mins = Math.round(s.chapters.reduce((n, c) => n + c.videos.reduce((m, x) => m + x.seconds, 0), 0) / 60);
      console.log(`${p.dir.padEnd(12)} ${s.slug.padEnd(16)} chapters=${String(s.chapters.length).padStart(2)} videos=${String(v).padStart(3)} ebooks=${String(e).padStart(2)} videoHours=${(mins / 60).toFixed(1)}`);
    }
  }
} else {
  log('wrote data/catalog.json');
}
await client.close();
