import fs from 'node:fs';
import { z } from 'astro/zod';

const slug = z.string().regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/);
const url = z.url({ protocol: /^https$/ });
const text = z.string().trim().min(1);
const optionalText = z.preprocess(
  (v) => (typeof v === 'string' && !v.trim() ? null : v),
  text.nullable(),
);
const source = z.object({ label: text, url });
// Reader-facing annotations are reviewed separately from the immutable, published issue.
const datedLink = z.strictObject({ label: text, url, date: z.iso.date() });
const plenary = z
  .strictObject({
    expedient: text,
    debate: datedLink.optional(),
    decision: datedLink.optional(),
    publication: datedLink.optional(),
  })
  .refine((p) => Boolean(p.debate || p.decision), {
    message: 'Cal acreditar el debat o l’acord',
  });
const correction = z.object({
  url,
  title: text.max(220).optional(),
  note: text.max(320).optional(),
});

const feed = source.extend({
  kind: z.enum(['rss', 'page', 'etauler', 'bopb']),
  source: z.enum(['Ajuntament', 'e-Tauler', 'BOPB', 'DOGC']).optional(),
  ens: z.string().optional(),
  query: z.string().optional(),
});

const config = z.object({
  name: text,
  region: text,
  timezone: text,
  newsletter: url.nullable(),
  feeds: z.array(feed),
  manual: z.array(source),
  corrections: z.array(correction).optional(),
});

const story = z
  .object({
    slug,
    title: text,
    topic: text,
    section: text,
    summary: text,
    paragraphs: z.array(text).min(1),
    follow: text,
    sources: z.array(source).min(1),
    art: z.enum(['vila', 'parc', 'escola', 'diners']).nullable(),
    image: url.nullable().optional(),
    imageAlt: optionalText.optional(),
    imageCredit: optionalText.optional(),
  })
  .refine((s) => !s.image || Boolean(s.imageCredit), {
    message: 'Falta imageCredit per a la fotografia oficial',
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
  actionable: z.boolean().optional(),
});

const novetat = z.object({
  id: text,
  title: text,
  source: z.enum(['Ajuntament', 'e-Tauler', 'BOPB', 'DOGC']),
  sourceUrl: url,
  section: text,
  topic: optionalText,
  published: z.iso.date(),
  expires: z.iso.date().nullable(),
  kind: z.enum(['noticia', 'edicte', 'anunci']),
  note: optionalText,
  image: url.nullable().optional(),
  imageAlt: optionalText.optional(),
});

const novetatsFeed = z.object({
  updated: z.iso.datetime({ offset: true }).nullable(),
  items: z.array(novetat),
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

export const niceStamp = (iso: string, timeZone: string) =>
  new Intl.DateTimeFormat('ca-ES', {
    dateStyle: 'long',
    timeStyle: 'short',
    timeZone,
  }).format(new Date(iso));

export const shortMonth = (s: string) =>
  ['gen', 'febr', 'març', 'abr', 'maig', 'juny', 'jul', 'ag', 'set', 'oct', 'nov', 'des'][
    +s.slice(5, 7) - 1
  ];

export const SECTION_PATHS = [
  'actualitat',
  'edicions',
  'terminis',
  'temes',
  'fonts',
  'butlleti',
] as const;

export const xmlEscape = (value: string) =>
  value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&apos;');

export const idFor = (name: string) =>
  name
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '');

export interface CombinedDeadline {
  title: string;
  detail: string;
  start: string | null;
  end: string;
  url: string;
  article: string | null;
  origin: 'editorial' | 'e-Tauler';
  actionable?: boolean;
  section?: string;
}

export function mediaCredit(source: string, townName: string) {
  return source === 'Ajuntament' ? `Ajuntament de ${townName}` : source;
}

function load(id: string) {
  const dir = 'municipis/' + slug.parse(id) + '/';
  const settings = config.parse(read(dir + 'municipi.json'));
  const allowedImageHosts = new Set(
    settings.feeds.map((f) => new URL(f.url).hostname.toLowerCase()),
  );
  const checkImageHost = (img: string | null | undefined, label: string) => {
    if (!img) return;
    const host = new URL(img).hostname.toLowerCase();
    if (!allowedImageHosts.has(host))
      throw Error(`Domini d'imatge no autoritzat (${host}) a ${label}`);
  };
  const novetatsPath = dir + 'novetats.json';
  const radar = fs.existsSync(novetatsPath)
    ? novetatsFeed.parse(read(novetatsPath))
    : { updated: null, items: [] as z.infer<typeof novetat>[] };
  for (const n of radar.items) checkImageHost(n.image, n.id);

  const plenaryPath = dir + 'fonts-del-ple.json';
  const plenaries = fs.existsSync(plenaryPath)
    ? z.record(z.string(), plenary).parse(read(plenaryPath))
    : {};

  const editions = fs
    .readdirSync(dir + 'edicions')
    .filter((f) => f.endsWith('.json'))
    .map((f) => {
      const key = slug.parse(f.slice(0, -5));
      const issue = edition.parse(read(dir + 'edicions/' + f));
      if (issue.pdf && !fs.existsSync('public' + issue.pdf))
        throw Error('Falta el PDF ' + issue.pdf);
      return {
        ...issue,
        key,
        articles: issue.articles.map((a) => {
          checkImageHost(a.image, `${key}/${a.slug}`);
          return {
            ...a,
            image: a.image ?? null,
            imageAlt: a.imageAlt ?? null,
            imageCredit: a.imageCredit ?? null,
            plenary: plenaries[key + '/' + a.slug],
            issue: key,
            date: issue.date,
            key: key + '/' + a.slug,
          };
        }),
      };
    })
    .sort((a, b) => b.date.localeCompare(a.date));
  if (!editions.length) throw Error('Falta una edició per a ' + id);
  const articles = editions.flatMap((e) => e.articles);
  const keys = new Set(articles.map((a) => a.key));
  if (keys.size !== articles.length) throw Error('Article duplicat');
  for (const key of Object.keys(plenaries))
    if (!keys.has(key)) throw Error('Fonts del ple sense article: ' + key);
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

  const knownUrls = new Set(dates.map((d) => d.url));
  const radarDates: CombinedDeadline[] = radar.items.flatMap((n) => {
    if (!n.expires || n.expires < n.published || knownUrls.has(n.sourceUrl)) return [];
    return [
      {
        title: n.title,
        detail: n.note || 'Exposició pública oficial al tauler d’edictes municipal.',
        start: n.published,
        end: n.expires,
        url: n.sourceUrl,
        article: null,
        origin: 'e-Tauler' as const,
        section: n.section,
      },
    ];
  });

  const allDates: CombinedDeadline[] = [
    ...dates.map((d) => ({ ...d, origin: 'editorial' as const })),
    ...radarDates,
  ].sort((a, b) => a.end.localeCompare(b.end));

  new Intl.DateTimeFormat('ca-ES', { timeZone: settings.timezone });
  return {
    ...settings,
    id,
    base: '/' + id + '/',
    dates,
    allDates,
    radar,
    editions,
    articles,
    topics,
  };
}

export const towns = fs
  .readdirSync('municipis', { withFileTypes: true })
  .filter((d) => d.isDirectory() && !d.name.startsWith('.'))
  .map((d) => load(d.name));

const defaultTown = towns.find((t) => t.id === (process.env.DEFAULT_TOWN || 'cardedeu'));
if (!defaultTown) throw Error('Configura DEFAULT_TOWN');
export const main = defaultTown;

export const homeFor = (town: Town) => (town === main ? '/' : town.base);

export type Town = ReturnType<typeof load>;
export type Article = Town['articles'][number];
export type Novetat = Town['radar']['items'][number];
