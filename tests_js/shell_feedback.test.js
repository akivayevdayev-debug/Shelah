/**
 * The "Was this answer helpful?" widget under an answer: what it draws, what a
 * rating sends (and for which stored answer), and the optional comment offered
 * beside the thanks for a few seconds after either thumb. Boots the real home page in jsdom (tests_js/helpers/shell_page.js).
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { openShellPage } = require('./helpers/shell_page');
const { fakeClerk, withClerk, SIGNED_IN_USER } = require('./helpers/shell_fakes');

const plain = (value) => JSON.parse(JSON.stringify(value));
const HISTORY_ID = '3f2b8c1e-4d5a-4e6f-8a9b-0c1d2e3f4a5b';

async function openFeedbackPage({ routes = {}, clerk = null } = {}) {
    const page = await openShellPage({
        fetch: { '/api/feedback': { ok: true }, ...routes },
        before: (window) => { if (clerk) withClerk(window, clerk); },
    });
    // ask-history.js is a module the harness does not run; only the id check is used here.
    page.window.ShelahAskHistory = { isHistoryId: (value) => /^[0-9a-f-]{36}$/.test(String(value)) };
    page.document.body.insertAdjacentHTML('beforeend', '<div id="feedbackHost"></div>');
    page.takeCalls();
    return page;
}

const render = (page, data, question = 'What is Shabbat?') => {
    page.window.__data = data;
    page.eval(`renderFeedbackWidget(document.getElementById('feedbackHost'), window.__data, ${JSON.stringify(question)})`);
};
const feedbackRequests = (page) => page.takeCalls().filter((request) => request.url === '/api/feedback');
const sent = (request) => JSON.parse(request.init.body);
const state = (page) => page.$('.answer-feedback')?.dataset.feedbackState;
// "Add a comment" (not the Edit button, which shares its class).
const commentToggle = (page) => page.$('.answer-feedback-comment-btn:not(.answer-feedback-edit)');
const openComment = (page) => page.click(commentToggle(page));

// Holds the widget's 10-second comment window so a test can close it on cue.
function holdCommentWindow(page) {
    const realSetTimeout = page.window.setTimeout;
    const held = [];
    page.window.setTimeout = (fn, ms, ...args) => {
        if (ms === 10000) { held.push(fn); return 0; }
        return realSetTimeout.call(page.window, fn, ms, ...args);
    };
    return async () => {
        held.splice(0).forEach((fn) => fn());
        await page.settle();
    };
}

test('with nowhere to draw, nothing happens', async () => {
    const page = await openFeedbackPage();
    try {
        assert.equal(page.eval(`renderFeedbackWidget(null, {}, 'q')`), undefined);
    } finally {
        page.close();
    }
});

test('the widget asks the question and offers a thumbs-up and a thumbs-down', async () => {
    const page = await openFeedbackPage();
    try {
        render(page, {});
        assert.equal(state(page), 'idle');
        assert.equal(page.$('.answer-feedback-prompt').textContent, 'Was this answer helpful?');
        const buttons = page.$$('.answer-feedback-btn');
        assert.deepEqual(buttons.map((button) => button.dataset.verdict), ['helpful', 'not_helpful']);
        assert.deepEqual(buttons.map((button) => button.getAttribute('aria-label')), ['Helpful', 'Not helpful']);
        assert.deepEqual(buttons.map((button) => button.getAttribute('aria-pressed')), ['false', 'false']);
        assert.ok(buttons.every((button) => button.querySelector('svg path')));
        assert.equal(commentToggle(page), null, 'no comment control before a rating');
    } finally {
        page.close();
    }
});

test('in Hebrew the prompt, labels and thanks are Hebrew', async () => {
    const page = await openFeedbackPage();
    try {
        page.eval(`t = (key, values) => window.ShelahI18n.translate('he', key, values)`);
        render(page, {});
        assert.equal(page.$('.answer-feedback-prompt').textContent, 'האם התשובה הייתה מועילה?');
        assert.deepEqual(page.$$('.answer-feedback-btn').map((button) => button.getAttribute('aria-label')), ['מועיל', 'לא מועיל']);
        page.click(page.$$('.answer-feedback-btn')[0]);
        assert.equal(page.$('.answer-feedback-thanks').textContent, 'תודה על המשוב!');
    } finally {
        page.close();
    }
});

test('a thumbs-up is sent at once with the answer\'s mode, language and stored id, then thanks the reader', async () => {
    const page = await openFeedbackPage({ clerk: fakeClerk({ user: SIGNED_IN_USER }) });
    try {
        render(page, { history_id: HISTORY_ID, meta: { mode: 'deep', language: 'he', fallback: true, safety_class: 'caution' } });
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        const [request] = feedbackRequests(page);
        assert.equal(request.init.method, 'POST');
        assert.equal(request.init.headers['Content-Type'], 'application/json');
        assert.equal(request.init.headers.Authorization, 'Bearer tok-1');
        assert.deepEqual(sent(request), {
            question: 'What is Shabbat?', verdict: 'helpful', comment: '', mode: 'deep', language: 'he',
            fallback: true, safety_class: 'caution', history_id: HISTORY_ID,
        });
        assert.equal(state(page), 'done');
        assert.equal(page.$('.answer-feedback-thanks').textContent, 'Thank you for your feedback!');
    } finally {
        page.close();
    }
});

test('an answer without metadata or a stored id is rated with the defaults and no link', async () => {
    const page = await openFeedbackPage();
    try {
        render(page, undefined, '');
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        assert.deepEqual(sent(feedbackRequests(page)[0]), {
            question: '', verdict: 'helpful', comment: '', mode: 'balanced', language: 'en', fallback: false, safety_class: 'ok',
        });
    } finally {
        page.close();
    }
});

test('which stored answer a rating is about: the owner\'s id, a public link\'s token, or none', async () => {
    const page = await openFeedbackPage();
    try {
        const link = (data) => plain(page.window.eval('feedbackAnswerLink')(data));
        assert.deepEqual(link({ history_id: ` ${HISTORY_ID} ` }), { history_id: HISTORY_ID });
        assert.deepEqual(link({ id: HISTORY_ID }), { history_id: HISTORY_ID });
        assert.deepEqual(link({ history_id: 'not-an-id' }), {});
        assert.deepEqual(link({ public: true, share_token: 'tok-1' }), { share_token: 'tok-1' });
        assert.deepEqual(link({ public: true }), {}, 'a public answer is never linked by id');
        assert.deepEqual(link({ public: true, history_id: HISTORY_ID }), {});
        assert.deepEqual(link(null), {});
        page.window.ShelahAskHistory = undefined;
        assert.deepEqual(link({ history_id: HISTORY_ID }), {});
    } finally {
        page.close();
    }
});

test('a thumbs-down is counted at once, thanks the reader and offers a comment box', async () => {
    const page = await openFeedbackPage();
    try {
        render(page, { history_id: HISTORY_ID });
        const [up, down] = page.$$('.answer-feedback-btn');
        page.click(down);
        await page.settle();
        const requests = feedbackRequests(page);
        assert.equal(requests.length, 1, 'the bare verdict, before any comment');
        assert.deepEqual([sent(requests[0]).verdict, sent(requests[0]).comment], ['not_helpful', '']);
        assert.equal(state(page), 'done');
        assert.deepEqual([up.disabled, down.disabled], [true, true]);
        assert.deepEqual([up.getAttribute('aria-pressed'), down.getAttribute('aria-pressed')], ['false', 'true']);
        assert.equal(page.$('.answer-feedback-thanks').textContent, 'Thank you for your feedback!');
        openComment(page);
        const textarea = page.$('.answer-feedback-comment-row textarea');
        assert.equal(textarea.getAttribute('maxlength'), '500');
        assert.equal(textarea.getAttribute('placeholder'), 'What went wrong? (optional)');
        assert.equal(page.$('.answer-feedback-submit').textContent, 'Send feedback');
    } finally {
        page.close();
    }
});

test('a comment is sent as a second rating with the same verdict, then the reader is thanked', async () => {
    const page = await openFeedbackPage();
    try {
        render(page, { history_id: HISTORY_ID });
        page.click(page.$$('.answer-feedback-btn')[1]);
        await page.settle();
        openComment(page);
        page.takeCalls();
        page.$('.answer-feedback-comment-row textarea').value = 'The source was wrong';
        page.click(page.$('.answer-feedback-submit'));
        await page.settle();
        const [request] = feedbackRequests(page);
        assert.deepEqual([sent(request).verdict, sent(request).comment], ['not_helpful', 'The source was wrong']);
        assert.equal(state(page), 'done');
        assert.equal(page.$('.answer-feedback-thanks').textContent, 'Thank you for your feedback!');
    } finally {
        page.close();
    }
});

test('an empty or blank comment sends nothing more and still thanks the reader', async () => {
    const page = await openFeedbackPage();
    try {
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[1]);
        await page.settle();
        openComment(page);
        page.takeCalls();
        page.$('.answer-feedback-comment-row textarea').value = '   ';
        page.click(page.$('.answer-feedback-submit'));
        await page.settle();
        assert.deepEqual(feedbackRequests(page), []);
        assert.equal(state(page), 'done');
    } finally {
        page.close();
    }
});

test('a second click on a rated answer is ignored', async () => {
    const page = await openFeedbackPage();
    try {
        render(page, {});
        const [up, down] = page.$$('.answer-feedback-btn');
        page.click(down);
        await page.settle();
        page.takeCalls();
        up.disabled = false;
        page.click(up);
        down.disabled = false;
        page.click(down);
        await page.settle();
        assert.deepEqual(feedbackRequests(page), []);
        assert.equal(state(page), 'done');
    } finally {
        page.close();
    }
});

test('a rating that cannot be sent is not the reader\'s problem', async () => {
    const page = await openFeedbackPage({ routes: { '/api/feedback': () => { throw new Error('offline'); } } });
    try {
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        assert.equal(state(page), 'done');
        assert.deepEqual(page.errors, []);
    } finally {
        page.close();
    }
});

// ── No thanks, and editing what was sent ─────────────────────────────────────

const ROW_ID = '0b6a3f58-2f5e-4c1d-9a7e-3d2b1c0a9f88';
const withRowId = { routes: { '/api/feedback': { success: true, id: ROW_ID } } };
const editRequests = (calls) => calls.filter((request) => request.url === `/api/feedback/${ROW_ID}`);

test('"No thanks" closes the comment prompt and keeps the thumbs-down', async () => {
    const page = await openFeedbackPage(withRowId);
    try {
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[1]);
        await page.settle();
        openComment(page);
        page.takeCalls();
        const noThanks = page.$('.answer-feedback-skip');
        assert.equal(noThanks.textContent.trim(), 'No thanks');
        page.click(noThanks);
        await page.settle();
        assert.equal(page.$('.answer-feedback-comment-row'), null);
        assert.equal(state(page), 'done');
        assert.deepEqual(page.takeCalls().filter((r) => r.url.startsWith('/api/feedback')), [], 'nothing un-sent, nothing re-sent');
        assert.equal(page.document.activeElement, page.$('.answer-feedback-edit'), 'focus lands on Edit, not the page');
    } finally {
        page.close();
    }
});

test('Escape in the thumbs-down prompt is the same as No thanks', async () => {
    const page = await openFeedbackPage(withRowId);
    try {
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[1]);
        await page.settle();
        openComment(page);
        page.key(page.$('.answer-feedback-comment-row textarea'), 'Escape');
        await page.settle();
        assert.equal(state(page), 'done');
    } finally {
        page.close();
    }
});

test('with a row id, the thumbs-down comment edits that row instead of adding a second one', async () => {
    const page = await openFeedbackPage(withRowId);
    try {
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[1]);
        await page.settle();
        openComment(page);
        page.takeCalls();
        page.$('.answer-feedback-comment-row textarea').value = 'Wrong verse';
        page.click(page.$('.answer-feedback-submit'));
        await page.settle();
        const calls = page.takeCalls();
        assert.deepEqual(calls.filter((request) => request.url === '/api/feedback'), []);
        const [edit] = editRequests(calls);
        assert.equal(edit.init.method, 'PATCH');
        assert.deepEqual(sent(edit), { verdict: 'not_helpful', comment: 'Wrong verse', question: 'What is Shabbat?' });
        assert.equal(state(page), 'done');
    } finally {
        page.close();
    }
});

test('Edit reopens the rating and comment, and Save changes the same row', async () => {
    const page = await openFeedbackPage(withRowId);
    try {
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[1]);
        await page.settle();
        openComment(page);
        page.$('.answer-feedback-comment-row textarea').value = 'Too long';
        page.click(page.$('.answer-feedback-submit'));
        await page.settle();
        page.takeCalls();

        page.click(page.$('.answer-feedback-edit'));
        assert.equal(state(page), 'editing');
        const [up, down] = page.$$('.answer-feedback-btn');
        assert.deepEqual([up.disabled, down.disabled], [false, false]);
        assert.deepEqual([up.getAttribute('aria-pressed'), down.getAttribute('aria-pressed')], ['false', 'true']);
        assert.equal(page.$('.answer-feedback-comment-row textarea').value, 'Too long');

        page.click(up);
        assert.deepEqual([up.getAttribute('aria-pressed'), down.getAttribute('aria-pressed')], ['true', 'false']);
        page.$('.answer-feedback-comment-row textarea').value = 'Fine on a second read';
        page.click(page.$('.answer-feedback-submit'));
        await page.settle();
        const [edit] = editRequests(page.takeCalls());
        assert.deepEqual(sent(edit), { verdict: 'helpful', comment: 'Fine on a second read', question: 'What is Shabbat?' });
        assert.equal(state(page), 'done');

        page.click(page.$('.answer-feedback-edit'));
        assert.equal(page.$$('.answer-feedback-btn')[0].getAttribute('aria-pressed'), 'true', 'the edit is remembered');
        assert.equal(page.$('.answer-feedback-comment-row textarea').value, 'Fine on a second read');
    } finally {
        page.close();
    }
});

test('Cancel leaves the feedback as it was and sends nothing', async () => {
    const page = await openFeedbackPage(withRowId);
    try {
        const closeWindow = holdCommentWindow(page);
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        await closeWindow();
        page.takeCalls();
        page.click(page.$('.answer-feedback-edit'));
        page.click(page.$$('.answer-feedback-btn')[1]);
        page.click(page.$('.answer-feedback-cancel'));
        await page.settle();
        assert.equal(state(page), 'done');
        assert.deepEqual(page.takeCalls().filter((r) => r.url.startsWith('/api/feedback')), []);
        page.click(page.$('.answer-feedback-edit'));
        assert.equal(page.$$('.answer-feedback-btn')[0].getAttribute('aria-pressed'), 'true');
    } finally {
        page.close();
    }
});

test('an edit the server refuses says so and stays open', async () => {
    const page = await openFeedbackPage({ routes: {
        '/api/feedback': (url) => (url === '/api/feedback'
            ? { success: true, id: ROW_ID }
            : { status: 404, body: { error: 'Not found' } }),
    } });
    try {
        const closeWindow = holdCommentWindow(page);
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        await closeWindow();
        page.click(page.$('.answer-feedback-edit'));
        page.click(page.$$('.answer-feedback-btn')[1]);
        page.click(page.$('.answer-feedback-submit'));
        await page.settle();
        assert.equal(state(page), 'editing');
        assert.equal(page.$('.answer-feedback-error').hidden, false);
    } finally {
        page.close();
    }
});

test('without a row id from the server there is no Edit, and the comment window still works', async () => {
    const page = await openFeedbackPage();
    try {
        const closeWindow = holdCommentWindow(page);
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        assert.equal(page.$('.answer-feedback-edit'), null);
        assert.ok(commentToggle(page));
        await closeWindow();
        assert.equal(commentToggle(page), null);
        assert.equal(page.$('.answer-feedback-edit'), null);
        assert.equal(page.$('.answer-feedback-thanks').textContent, 'Thank you for your feedback!', 'the thanks stay');
    } finally {
        page.close();
    }
});

test('after a rating "Add a comment" shows beside the thanks for 10 seconds, then Edit takes its place', async () => {
    const page = await openFeedbackPage(withRowId);
    try {
        const closeWindow = holdCommentWindow(page);
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        assert.equal(state(page), 'done');
        assert.equal(page.$('.answer-feedback-thanks').textContent, 'Thank you for your feedback!');
        assert.ok(commentToggle(page), 'offered right after the rating');
        assert.equal(page.$('.answer-feedback-edit'), null);
        await closeWindow();
        assert.equal(commentToggle(page), null, 'gone once the window closes');
        assert.ok(page.$('.answer-feedback-edit'));
    } finally {
        page.close();
    }
});

test('the comment window waits while the reader is writing', async () => {
    const page = await openFeedbackPage(withRowId);
    try {
        const closeWindow = holdCommentWindow(page);
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        openComment(page);
        await closeWindow();
        assert.ok(page.$('.answer-feedback-comment-row textarea'), 'the box stays open');
        assert.ok(commentToggle(page));
    } finally {
        page.close();
    }
});

test('"Add a comment" stays while a keyboard or pointer reader is on it, then leaves without dropping focus', async () => {
    const page = await openFeedbackPage(withRowId);
    try {
        const closeWindow = holdCommentWindow(page);
        const heldTimeout = page.window.setTimeout;
        const retries = [];
        page.window.setTimeout = (fn, ms, ...args) => (ms === 2000 ? retries.push(fn) : heldTimeout(fn, ms, ...args));
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        const toggle = commentToggle(page);
        toggle.focus();
        let resting = true;
        toggle.matches = (selector) => resting && selector === ':focus-visible';
        await closeWindow();
        assert.equal(commentToggle(page), toggle, 'not removed from under the reader');

        resting = false;
        toggle.dispatchEvent(new page.window.Event('mouseleave'));
        assert.equal(retries.length, 1, 'a moment more once they leave');
        retries.shift()();
        await page.settle();
        assert.equal(commentToggle(page), null);
        assert.equal(page.document.activeElement, page.$('.answer-feedback-edit'), 'focus moves to Edit');
    } finally {
        page.close();
    }
});

test('a comment that cannot be sent stays in the box with an error, and Cmd+Enter tries again', async () => {
    let online = true;
    const page = await openFeedbackPage({ routes: {
        '/api/feedback': () => {
            if (!online) throw new TypeError('Failed to fetch');
            return { ok: true };
        },
    } });
    try {
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[1]);
        await page.settle();
        openComment(page);
        const field = page.$('.answer-feedback-comment-row textarea');
        field.value = 'Wrong source';
        online = false;
        page.click(page.$('.answer-feedback-submit'));
        await page.settle();
        assert.equal(page.$('.answer-feedback-error').hidden, false);
        assert.equal(field.value, 'Wrong source');
        assert.equal(page.$('.answer-feedback-submit').disabled, false);
        assert.equal(page.document.activeElement, field);

        online = true;
        page.takeCalls();
        page.key(field, 'Enter', { metaKey: true });
        await page.settle();
        assert.equal(sent(feedbackRequests(page)[0]).comment, 'Wrong source');
        assert.equal(state(page), 'done');
    } finally {
        page.close();
    }
});

test('pressing "Add a comment" again puts the box away and keeps focus on the button', async () => {
    const page = await openFeedbackPage();
    try {
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        openComment(page);
        openComment(page);
        assert.equal(page.$('.answer-feedback-comment-row'), null);
        assert.equal(commentToggle(page).getAttribute('aria-expanded'), 'false');
        assert.equal(page.document.activeElement, commentToggle(page));
    } finally {
        page.close();
    }
});

test('Escape leaves the editor without sending, and a save that loses the network says so', async () => {
    const page = await openFeedbackPage({ routes: {
        '/api/feedback': (url) => {
            if (url !== '/api/feedback') throw new TypeError('Failed to fetch');
            return { success: true, id: ROW_ID };
        },
    } });
    try {
        const closeWindow = holdCommentWindow(page);
        render(page, {});
        page.click(page.$$('.answer-feedback-btn')[0]);
        await page.settle();
        await closeWindow();
        page.click(page.$('.answer-feedback-edit'));
        page.takeCalls();
        page.key(page.$('.answer-feedback-comment-row textarea'), 'Escape');
        assert.equal(state(page), 'done');
        assert.deepEqual(page.takeCalls(), []);

        page.click(page.$('.answer-feedback-edit'));
        page.click(page.$('.answer-feedback-submit'));
        await page.settle();
        assert.equal(state(page), 'editing');
        assert.equal(page.$('.answer-feedback-error').hidden, false);
    } finally {
        page.close();
    }
});
