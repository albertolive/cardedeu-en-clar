import { towns, type Town } from '../../lib/catalog';
export function getStaticPaths() {
  return process.env.SITE_URL
    ? towns.map((town) => ({ params: { town: town.id }, props: { town } }))
    : [];
}
const esc = (x: string) => x.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
export function GET({ site, props: { town: t } }: { site: URL; props: { town: Town } }) {
  const base = new URL(t.base, site);
  const title = esc(t.name) + ' en clar';
  const items = t.editions
    .map((e) => {
      const link = new URL('edicions/' + e.key + '/', base);
      return (
        '<item><title>' +
        esc(e.title) +
        '</title><link>' +
        link +
        '</link><guid>' +
        link +
        '</guid><pubDate>' +
        new Date(e.date).toUTCString() +
        '</pubDate><description>' +
        esc(e.articles[0].summary) +
        '</description></item>'
      );
    })
    .join('');
  return new Response(
    '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>' +
      title +
      '</title><link>' +
      base +
      '</link><description>Butlletí veïnal mensual</description><language>ca</language>' +
      items +
      '</channel></rss>',
  );
}
