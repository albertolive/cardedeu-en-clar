import { towns, type Town } from '../../lib/catalog';
export function getStaticPaths() {
  return towns.map((town) => ({ params: { town: town.id }, props: { town } }));
}
export function GET({ props: { town } }: { props: { town: Town } }) {
  return Response.json(
    town.articles.map((a) => ({
      url: town.base + 'articles/' + a.key + '/',
      title: a.title + ' · ' + a.issue,
      text: [a.title, a.section, a.topic, a.issue, a.summary, ...a.paragraphs, a.follow].join(' '),
    })),
  );
}
