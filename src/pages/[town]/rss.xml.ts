import { main, towns, type Town } from '../../lib/catalog';

export function getStaticPaths() {
  return process.env.SITE_URL
    ? towns.map((town) => ({ params: { town: town.id }, props: { town } }))
    : [];
}

const esc = (x: string) =>
  x
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');

export function GET({ site, props: { town: t } }: { site: URL; props: { town: Town } }) {
  const home = new URL(t === main ? '/' : t.base, site);
  const self = new URL(t.base + 'rss.xml', site);
  const title = esc(t.name) + ' en clar';

  const articleItems = t.articles.slice(0, 20).map((a) => {
    const link = new URL(t.base + 'articles/' + a.key + '/', site);
    return (
      '<item><title>' +
      esc(a.title) +
      '</title><link>' +
      link +
      '</link><guid isPermaLink="true">' +
      link +
      '</guid><category>' +
      esc(a.section) +
      '</category><pubDate>' +
      new Date(a.date + 'T08:00:00Z').toUTCString() +
      '</pubDate><description>' +
      esc(a.summary) +
      '</description></item>'
    );
  });

  const radarItems = t.radar.items.slice(0, 15).map((n) => {
    return (
      '<item><title>' +
      esc(`[${n.source}] ${n.title}`) +
      '</title><link>' +
      esc(n.sourceUrl) +
      '</link><guid isPermaLink="true">' +
      esc(n.sourceUrl) +
      '</guid><category>' +
      esc(n.section) +
      '</category><pubDate>' +
      new Date(n.published + 'T09:00:00Z').toUTCString() +
      '</pubDate><description>' +
      esc(n.note || `Publicació oficial de ${n.source} (${n.section}).`) +
      '</description></item>'
    );
  });

  const xml =
    '<?xml version="1.0" encoding="UTF-8"?>' +
    '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">' +
    '<channel><title>' +
    title +
    '</title><link>' +
    home +
    '</link><atom:link href="' +
    self +
    '" rel="self" type="application/rss+xml"/>' +
    '<description>Butlletí veïnal independent i seguiment oficial de ' +
    esc(t.name) +
    '</description><language>ca</language>' +
    [...articleItems, ...radarItems].join('') +
    '</channel></rss>';

  return new Response(xml, {
    headers: { 'Content-Type': 'application/rss+xml; charset=utf-8' },
  });
}
