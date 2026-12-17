import { SECTION_PATHS, homeFor, idFor, towns, xmlEscape } from '../lib/catalog';

export function GET({ site }: { site?: URL }) {
  if (!site) {
    return new Response(
      '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>',
      { headers: { 'Content-Type': 'application/xml; charset=utf-8' } },
    );
  }

  const entries: { loc: string; lastmod?: string }[] = [];
  for (const t of towns) {
    const latest = [t.editions[0].date, t.radar.updated?.slice(0, 10)]
      .filter((d): d is string => Boolean(d))
      .sort()
      .at(-1)!;
    entries.push({ loc: new URL(homeFor(t), site).toString(), lastmod: latest });
    for (const section of SECTION_PATHS) {
      entries.push({ loc: new URL(t.base + section + '/', site).toString(), lastmod: latest });
    }
    for (const e of t.editions) {
      entries.push({
        loc: new URL(t.base + 'edicions/' + e.key + '/', site).toString(),
        lastmod: e.date,
      });
    }
    for (const a of t.articles) {
      entries.push({
        loc: new URL(t.base + 'articles/' + a.key + '/', site).toString(),
        lastmod: a.date,
      });
    }
    for (const topic of t.topics) {
      entries.push({
        loc: new URL(t.base + 'temes/' + idFor(topic) + '/', site).toString(),
        lastmod: latest,
      });
    }
  }

  const body = entries
    .map(
      (e) =>
        `<url><loc>${xmlEscape(e.loc)}</loc>${e.lastmod ? `<lastmod>${e.lastmod}</lastmod>` : ''}</url>`,
    )
    .join('');

  return new Response(
    `<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">${body}</urlset>`,
    { headers: { 'Content-Type': 'application/xml; charset=utf-8' } },
  );
}
