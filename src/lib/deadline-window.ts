export function deadlineWindow(timeZone: string, now = new Date()) {
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone }).format(now);
  // Monthly preparation is scheduled for the first of each month. Exclude its whole date:
  // sources that give a date but no time do not establish an earlier deadline on that day.
  const nextIssue = new Date(Date.UTC(+today.slice(0, 4), +today.slice(5, 7), 1))
    .toISOString()
    .slice(0, 10);
  return { today, nextIssue };
}

export function endsBeforeNextIssue(end: string, window: ReturnType<typeof deadlineWindow>) {
  return end >= window.today && end < window.nextIssue;
}
