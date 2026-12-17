import { homeFor, towns, xmlEscape, type Town } from '../../lib/catalog';

export function getStaticPaths() {
  return process.env.SITE_URL
    ? towns.map((town) => ({ params: { town: town.id }, props: { town } }))
    : [];
}

function rssItem(item: {
  title: string;
  link: string;
  section: string;
  pubDate: string;
  description: string;
}) {
  const safeLink = xmlEscape(item.link);
  return (
    `<item><title>${xmlEscape(item.title)}</title>` +
    `<link>${safeLink}</link>` +
    `<guid isPermaLink="true">${safeLink}</guid>` +
    `<category>${xmlEscape(item.section)}</category>` +
    `<pubDate>${item.pubDate}</pubDate>` +
    `<description>${xmlEscape(item.description)}</description></item>`
  );
}

export function GET({ site, props: { town: t } }: { site: URL; props: { town: Town } }) {
  const home = xmlEscape(new URL(homeFor(t), site).toString());
  const self = xmlEscape(new URL(t.base + 'rss.xml', site).toString());
  const title = xmlEscape(t.name) + ' en clar';

  const articleEntries = t.articles.map((a) => ({
    ts: Date.parse(a.date + 'T08:00:00Z'),
    title: a.title,
    link: new URL(t.base + 'articles/' + a.key + '/', site).toString(),
    section: a.section,
    pubDate: new Date(a.date + 'T08:00:00Z').toUTCString(),
    description: a.summary,
  }));

  const radarEntries = t.radar.items.map((n) => ({
    ts: Date.parse(n.published + 'T09:00:00Z'),
    title: `[${n.source}] ${n.title}`,
    link: n.sourceUrl,
    section: n.section,
    pubDate: new Date(n.published + 'T09:00:00Z').toUTCString(),
    description: n.note || `Publicació oficial de ${n.source} (${n.section}).`,
  }));

  const items = [...articleEntries, ...radarEntries]
    .sort((a, b) => b.ts - a.ts || a.title.localeCompare(b.title, 'ca'))
    .slice(0, 35)
    .map(rssItem);

  const xml =
    '<?xml version="1.0" encoding="UTF-8"?>' +
    '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">' +
    `<channel><title>${title}</title><link>${home}</link>` +
    `<atom:link href="${self}" rel="self" type="application/rss+xml"/>` +
    `<description>Butlletí veïnal independent i seguiment oficial de ${xmlEscape(t.name)}</description>` +
    `<language>ca</language>${items.join('')}</channel></rss>`;

  return new Response(xml, {
    headers: { 'Content-Type': 'application/rss+xml; charset=utf-8' },
  });
}
