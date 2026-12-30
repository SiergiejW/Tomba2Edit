// The service that turns automatic crash reports into GitHub issues, as a Cloudflare Worker.
//
// The GitHub token stays here. It must not be in the program, where anyone could read it.
//
// Setup:
// 1. On GitHub, make a fine-grained token for this repository only, with Issues: read and write.
// 2. On Cloudflare, make a Worker with this file, add the token as the secret GITHUB_TOKEN, and
//    the variable REPO, for example SiergiejW/Tomba2Edit.
// 3. Put the Worker's https address in SERVICE in gui/crash_report.py and make a release.
//
// The same crash is not reported twice while its issue is open, and at most LIMIT are accepted a day.

const LIMIT = 30;
const MAX_BYTES = 20000;
const LABEL = 'crash-report';

const answer = (status, text) => new Response(text, { status });
// No mentions: a report must not notify people on GitHub.
const plain = (text) => text.replace(/@/g, '@\u200b');

export default {
  async fetch(request, env) {
    if (request.method !== 'POST') return answer(405, 'POST only');
    const raw = await request.text();
    if (raw.length > MAX_BYTES) return answer(413, 'Too long');
    let report;
    try {
      report = JSON.parse(raw);
    } catch {
      return answer(400, 'Not JSON');
    }
    const { title, body } = report ?? {};
    if (typeof title !== 'string' || typeof body !== 'string' || !title.startsWith('Crash: ')) {
      return answer(400, 'Not a report');
    }
    const github = (path, options = {}) =>
      fetch(`https://api.github.com/repos/${env.REPO}/issues${path}`, {
        ...options,
        headers: {
          Authorization: `Bearer ${env.GITHUB_TOKEN}`,
          Accept: 'application/vnd.github+json',
          'User-Agent': 'Tomba2Edit-crash-service',
        },
      });
    const name = plain(title).slice(0, 150);
    const list = await github(`?labels=${LABEL}&state=all&per_page=100`);
    if (!list.ok) return answer(502, 'GitHub refused the request');
    const issues = await list.json();
    if (issues.some((issue) => issue.state === 'open' && issue.title === name)) {
      return answer(200, 'Already reported');
    }
    const yesterday = Date.now() - 24 * 60 * 60 * 1000;
    if (issues.filter((issue) => Date.parse(issue.created_at) > yesterday).length >= LIMIT) {
      return answer(429, 'Too many reports today');
    }
    const made = await github('', {
      method: 'POST',
      body: JSON.stringify({ title: name, body: plain(body), labels: [LABEL] }),
    });
    return made.ok ? answer(201, 'Reported') : answer(502, 'GitHub refused the report');
  },
};
