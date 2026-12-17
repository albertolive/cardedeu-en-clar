import fs from 'node:fs';
import { z } from 'astro/zod';
const slug = z.string().regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/);
const url = z.url({ protocol: /^https$/ });
const source = z.object({ label: z.string(), url });
const config = z.object({
  name: z.string().min(1),
  region: z.string(),
  timezone: z.string(),
  newsletter: url.nullable(),
  feeds: z.array(source.extend({ kind: z.enum(['rss', 'page']) })),
  manual: z.array(source),
});
const text = z.string().trim().min(1);
const story = z.object({
  slug,
  title: text,
  topic: text,
  section: text,
  summary: text,
  paragraphs: z.array(text).min(1),
  follow: text,
  sources: z.array(source).min(1),
  art: z.enum(['vila', 'parc', 'escola', 'diners']).nullable(),
});
const edition = z.object({
  date: z.iso.date(),
  number: text,
  title: text,
  pilot: z.boolean(),
  pdf: z
    .string()
    .regex(/^\/pdf\/[\w-]+\.pdf$/)
    .nullable(),
  articles: z.array(story).min(1),
});
const deadline = z.object({
  title: text,
  detail: text,
  start: z.iso.date().nullable(),
  end: z.iso.date(),
  url,
  article: text,
});
function read(file: string) {
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}
export const month = (s: string) =>
  new Intl.DateTimeFormat('ca-ES', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(
    new Date(s),
  );
export const nice = (s: string) =>
  new Intl.DateTimeFormat('ca-ES', { dateStyle: 'long', timeZone: 'UTC' }).format(new Date(s));
export const shortMonth = (s: string) =>
  ['gen', 'febr', 'març', 'abr', 'maig', 'juny', 'jul', 'ag', 'set', 'oct', 'nov', 'des'][
    +s.slice(5, 7) - 1
  ];
export const idFor = (name: string) =>
  name
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '');
function load(id: string) {
  const dir = 'municipis/' + slug.parse(id) + '/';
  const settings = config.parse(read(dir + 'municipi.json'));
  const editions = fs
    .readdirSync(dir + 'edicions')
    .filter((f) => f.endsWith('.json'))
    .map((f) => {
      const key = slug.parse(f.slice(0, -5));
      const issue = edition.parse(read(dir + 'edicions/' + f));
      if (issue.pdf && !fs.existsSync('public' + issue.pdf)) throw Error('Falta el PDF ' + issue.pdf);
      return {
        ...issue,
        key,
        articles: issue.articles.map((a) => ({
          ...a,
          issue: key,
          date: issue.date,
          key: key + '/' + a.slug,
        })),
      };
    })
    .sort((a, b) => b.date.localeCompare(a.date));
  if (!editions.length) throw Error('Falta una edició per a ' + id);
  const articles = editions.flatMap((e) => e.articles);
  const keys = new Set(articles.map((a) => a.key));
  if (keys.size !== articles.length) throw Error('Article duplicat');
  const topics = [...new Set(articles.map((a) => a.topic))];
  if (new Set(topics.map((t) => slug.parse(idFor(t)))).size !== topics.length)
    throw Error('Conflicte de temes');
  const dates = deadline
    .array()
    .parse(read(dir + 'terminis.json'))
    .sort((a, b) => a.end.localeCompare(b.end));
  for (const d of dates)
    if ((d.start && d.start > d.end) || !keys.has(d.article))
      throw Error('Termini invàlid: ' + d.title);
  new Intl.DateTimeFormat('ca-ES', { timeZone: settings.timezone });
  return { ...settings, id, base: '/' + id + '/', dates, editions, articles, topics };
}
export const towns = fs
  .readdirSync('municipis', { withFileTypes: true })
  .filter((d) => d.isDirectory() && !d.name.startsWith('.'))
  .map((d) => load(d.name));
export const main = towns.find((t) => t.id === (process.env.DEFAULT_TOWN || 'cardedeu'))!;
if (!main) throw Error('Configura DEFAULT_TOWN');
export type Town = ReturnType<typeof load>;
export type Article = Town['articles'][number];
