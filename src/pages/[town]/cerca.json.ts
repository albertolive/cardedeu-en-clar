import { month, nice, towns, type Town } from '../../lib/catalog';

export function getStaticPaths() {
  return towns.map((town) => ({ params: { town: town.id }, props: { town } }));
}

export function GET({ props: { town } }: { props: { town: Town } }) {
  const articles = town.articles.map((a) => ({
    url: town.base + 'articles/' + a.key + '/',
    title: a.title,
    meta: `Article · ${a.section} · ${month(a.date)}`,
    external: false,
    text: [a.title, a.section, a.topic, a.issue, a.summary, ...a.paragraphs, a.follow].join(' '),
  }));
  const official = town.radar.items.map((n) => ({
    url: n.sourceUrl,
    title: n.title,
    meta: `${n.source} · ${n.section} · ${nice(n.published)} · Web oficial`,
    external: true,
    text: [n.title, n.source, n.section, n.topic || '', n.published, n.note || ''].join(' '),
  }));
  return Response.json([...articles, ...official]);
}
