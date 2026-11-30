/**
 * lib/util.mjs — tiny shared helpers (no deps).
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
export const P = (...p) => path.join(ROOT, ...p);

export function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

export const nowIso = () => new Date().toISOString();

/** slug: "Chapter 4 - Sound Waves" -> "chapter-4-sound-waves" */
export function slug(s, max = 90) {
  return String(s ?? '')
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/['"]/g, '')
    .replace(/[^a-zA-Z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .toLowerCase()
    .slice(0, max) || 'untitled';
}

/** "4" -> "04" ; "12" -> "12" */
export const pad2 = (n) => String(n).padStart(2, '0');

export function readJson(file, fallback = null) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return fallback; }
}

export function writeJson(file, data) {
  ensureDir(path.dirname(file));
  fs.writeFileSync(file, JSON.stringify(data, null, 2));
  return file;
}

export function logger(tag, file) {
  const out = file ? (ensureDir(path.dirname(file)), fs.createWriteStream(file, { flags: 'a' })) : null;
  return (...a) => {
    const line = `[${new Date().toISOString()}] ${tag} ${a.map(x => typeof x === 'string' ? x : JSON.stringify(x)).join(' ')}`;
    console.log(line);
    out?.write(line + '\n');
  };
}

export function humanSize(bytes) {
  if (!Number.isFinite(bytes)) return '?';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0, n = bytes;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(n < 10 && i > 0 ? 2 : 0)}${u[i]}`;
}

/**
 * Subject folder names.
 *
 * A package normally has one course per subject, but the olympiad packages
 * carry several tracks of the same subject (e.g. "Olympiad Class-10_Physics(NSEJS)"
 * and "..._Physics(INJSO)"). The track is the trailing parenthesised token, so
 * the second and later tracks of a slug get a suffix:
 *
 *   physics            (first/only track)
 *   physics-injso      (another track of the same subject)
 *
 * @param {Array<{id:number,slug:string,name:string}>} courses
 * @returns {Map<number,string>} courseId -> folder name
 */
export function subjectDirMap(courses) {
  const seen = new Map();
  const out = new Map();
  for (const c of courses) {
    const base = slug(c.slug, 40);
    const n = (seen.get(base) ?? 0) + 1;
    seen.set(base, n);
    const token = /\(([^)]+)\)\s*$/.exec(c.name ?? '')?.[1];
    out.set(c.id, n === 1 || !token ? base : `${base}-${slug(token, 20)}`);
  }
  return out;
}
