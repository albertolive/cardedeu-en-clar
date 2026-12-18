import assert from 'node:assert/strict';
import test from 'node:test';
import { deadlineWindow, endsBeforeNextIssue } from '../src/lib/deadline-window.ts';

test('front-page deadlines run through midnight before the next monthly issue', () => {
  const window = deadlineWindow('Europe/Madrid', new Date('2026-12-30T23:15:00Z'));
  assert.deepEqual(window, { today: '2026-12-31', nextIssue: '2027-01-01' });
  assert.equal(endsBeforeNextIssue('2026-12-30', window), false);
  assert.equal(endsBeforeNextIssue('2026-12-31', window), true);
  assert.equal(endsBeforeNextIssue('2027-01-01', window), false);
  assert.equal(endsBeforeNextIssue('2027-01-13', window), false);
});

test('the first of the month starts a new window in the town time zone', () => {
  const instant = new Date('2026-12-31T23:15:00Z');
  const madrid = deadlineWindow('Europe/Madrid', instant);
  assert.deepEqual(madrid, { today: '2027-01-01', nextIssue: '2027-02-01' });
  assert.equal(endsBeforeNextIssue('2027-01-01', madrid), true);
  assert.equal(endsBeforeNextIssue('2027-02-01', madrid), false);
  assert.deepEqual(deadlineWindow('Europe/London', instant), {
    today: '2026-12-31',
    nextIssue: '2027-01-01',
  });
});
