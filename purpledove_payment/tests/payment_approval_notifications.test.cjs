const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

const source = readFileSync(
    process.env.PAYMENT_NOTIFICATION_SCRIPT ||
        join(__dirname, "../public/js/payment_approval_notifications.js"),
    "utf8"
);
const INTERVAL = 30 * 60 * 1000;
const CARD_ID = "pd-payment-approval-reminder";

function desk(initialPayments = [], options = {}) {
    const handlers = {};
    const timers = new Map();
    const cards = [];
    const routes = [];
    const errors = [];
    const nativeAlerts = [];
    let legacyRemoved = false;
    let now = Date.parse("2026-12-14T12:00:00Z");
    let payments = initialPayments;
    let failure;
    let nextTimer = 0;
    let calls = 0;
    const document = { body: {}, visibilityState: "visible" };
    const escape = (value) => String(value).replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
    function $(target) {
        if (target === "#alert-container .desk-alert") {
            return { has: (selector) => {
                assert.equal(selector, '[data-action="view-payments"]');
                return { remove: () => { legacyRemoved = true; } };
            } };
        }
        if (target === "<div>") return { remove() {} };
        if (target === document) {
            return {
                on: (event, callback) => { handlers[event] = callback; },
                ready: (callback) => { handlers.document_ready = callback; },
            };
        }
        if (target === `#${CARD_ID}`) {
            return { remove: () => cards.filter((c) => !c.removed).forEach((c) => { c.removed = true; }) };
        }
        assert.match(target.trim(), /^<aside/);
        const card = { html: target, actions: {}, removed: false };
        const wrapper = {
            on: (event, selector, callback) => { card.actions[selector] = callback; return wrapper; },
            appendTo: () => { cards.push(card); return wrapper; },
        };
        return wrapper;
    }
    const context = {
        document,
        window: { addEventListener: (event, callback) => { handlers[event] = callback; } },
        console: { error: (...args) => errors.push(args) },
        $,
        __: (text, args = []) => text.replace(/\{(\d+)\}/g, (_, n) => args[n]),
        Date: { now: () => now },
        setTimeout: (callback, delay = 0) => {
            timers.set(++nextTimer, { callback, at: now + delay });
            return nextTimer;
        },
        clearTimeout: (id) => timers.delete(id),
        frappe: {
            app: options.started ? {} : undefined,
            session: { user: "approver@example.test" },
            utils: {
                escape_html: escape,
                icon: (name) => `<svg class="icon" data-icon="${name}"></svg>`,
            },
            realtime: {
                on: (event, callback) => { handlers[event] = callback; },
                socket: options.socket === false ? undefined : {
                    on: (event, callback) => { handlers[event] = callback; },
                },
            },
            call: async () => {
                calls++;
                if (failure) throw failure;
                return { message: { payments } };
            },
            set_route: (...args) => routes.push(args),
            show_alert: (...args) => { nativeAlerts.push(args); return { remove() {} }; },
        },
    };
    const load = () => runInNewContext(source, context);
    load();
    const app = {
        cards, routes, handlers, errors, document, nativeAlerts,
        get legacyRemoved() { return legacyRemoved; },
        nativeAlert: (...args) => context.frappe.show_alert(...args),
        get calls() { return calls; },
        get visible() { return cards.filter((card) => !card.removed); },
        get reminderTimers() { return [...timers.values()].filter((t) => t.at - now > 1000); },
        setPayments(value) { payments = value; },
        setFailure(value) { failure = value; },
        setUser(value) { context.frappe.session.user = value; },
        loadAgain: load,
        dismiss() { app.visible[0].actions['[data-action="dismiss-reminder"]'](); },
        review() {
            let prevented = false;
            app.visible[0].actions['[data-action="review-payments"]']({ preventDefault: () => { prevented = true; } });
            assert.equal(prevented, true);
        },
        async advance(milliseconds) {
            const until = now + milliseconds;
            for (;;) {
                const entry = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
                if (!entry || entry[1].at > until) break;
                now = entry[1].at;
                timers.delete(entry[0]);
                await entry[1].callback();
                await Promise.resolve();
            }
            now = until;
        },
        async start() { handlers.app_ready(); await app.advance(300); },
    };
    return app;
}

const payment = { name: "payment-1", wallet_name: "Lassod HR" };
const threePayments = [payment, { ...payment, name: "payment-2" }, { ...payment, name: "payment-3" }];

test("three payments from one wallet produce one compact summary and action", async () => {
    const app = desk(threePayments);
    await app.start();
    assert.equal(app.visible.length, 1);
    assert.match(app.visible[0].html, /Action Required/);
    assert.match(app.visible[0].html, /Lassod HR has 3 payments awaiting your approval/);
    assert.equal((app.visible[0].html.match(/Lassod HR/g) || []).length, 1);
    assert.equal((app.visible[0].html.match(/Review payments/g) || []).length, 1);
    assert.match(app.visible[0].html, /role="status"/);
});

test("an empty queue never displays a reminder", async () => {
    const app = desk();
    await app.start();
    await app.advance(INTERVAL);
    assert.equal(app.visible.length, 0);
});

test("closing the card does not reopen it before 30 minutes", async () => {
    const app = desk([payment]);
    await app.start();
    app.dismiss();
    await app.advance(INTERVAL - 1);
    assert.equal(app.visible.length, 0);
    assert.equal(app.calls, 1);
});

test("an unaddressed payment reappears exactly 30 minutes after the reminder", async () => {
    const app = desk([payment]);
    await app.start();
    app.dismiss();
    await app.advance(INTERVAL);
    assert.equal(app.calls, 2);
    assert.equal(app.visible.length, 1);
    assert.equal(app.cards.length, 2);
});

test("an open card does not stack another card at the 30-minute check", async () => {
    const app = desk(threePayments);
    await app.start();
    await app.advance(INTERVAL * 3);
    assert.equal(app.calls, 4);
    assert.equal(app.visible.length, 1);
    assert.equal(app.cards.length, 1);
});

test("approving all payments before the repeat stops the popup", async () => {
    const app = desk([payment]);
    await app.start();
    app.dismiss();
    app.setPayments([]);
    await app.advance(INTERVAL);
    assert.equal(app.visible.length, 0);
    assert.equal(app.cards.length, 1);
});

test("approving the last payment removes an open reminder immediately", async () => {
    const app = desk([payment]);
    await app.start();
    app.setPayments([]);
    app.handlers.virtual_payment_approval_changed();
    await app.advance(300);
    assert.equal(app.visible.length, 0);
});

test("a new login shows unchanged pending work after the previous reminder was dismissed", async () => {
    const app = desk([payment]);
    await app.start();
    app.dismiss();
    app.setUser("Guest");
    app.handlers.connect();
    await app.advance(300);
    assert.equal(app.visible.length, 0);
    app.setUser("approver@example.test");
    app.handlers.app_ready();
    await app.advance(300);
    assert.equal(app.visible.length, 1);
});

test("a new Desk startup reopens dismissed reminders even for the same user", async () => {
    const app = desk([payment]);
    await app.start();
    app.dismiss();
    app.handlers.app_ready();
    await app.advance(300);
    assert.equal(app.visible.length, 1);
});

test("a fresh page login has no dismissal state carried from the previous page", async () => {
    const previous = desk([payment]);
    await previous.start();
    previous.dismiss();
    const next = desk([payment]);
    await next.start();
    assert.equal(next.visible.length, 1);
});

test("restoring a cached browser page always shows pending approvals again", async () => {
    const app = desk([payment], { started: true });
    await app.start();
    app.dismiss();
    app.handlers.pageshow({ persisted: true });
    await app.advance(300);
    assert.equal(app.visible.length, 1);
});

test("existing legacy payment cards are removed when the new reminder starts", async () => {
    const app = desk([payment]);
    await app.start();
    assert.equal(app.legacyRemoved, true);
    assert.equal(app.visible.length, 1);
});

test("legacy payment alerts are redirected instead of stacking native cards", async () => {
    const app = desk(threePayments);
    await app.start();
    const legacy = { message: "Action Required", subtitle:
        '<a href="/app/virtual-payment" data-action="view-payments">View pending payments (3)</a>' };
    const placeholder = app.nativeAlert(legacy, 30);
    placeholder.remove();
    app.nativeAlert(legacy, 30);
    await app.advance(300);
    assert.equal(app.nativeAlerts.length, 0);
    assert.equal(app.visible.length, 1);
    assert.equal(app.cards.length, 1);
});

test("other Desk alerts retain their original behavior", async () => {
    const app = desk([payment]);
    const message = { message: "Saved", subtitle: "Your document was saved" };
    app.nativeAlert(message, 7);
    assert.equal(app.nativeAlerts.length, 1);
    assert.equal(app.nativeAlerts[0][0], message);
    assert.equal(app.nativeAlerts[0][1], 7);
});

test("loading both raw and bundled scripts creates only one controller and timer", async () => {
    const app = desk([payment], { started: true });
    app.loadAgain();
    app.handlers.app_ready();
    app.handlers.document_ready();
    await app.advance(300);
    app.loadAgain();
    await app.advance(300);
    assert.equal(app.calls, 1);
    assert.equal(app.visible.length, 1);
    assert.equal(app.reminderTimers.length, 1);
});

test("a reconnect does not reopen a closed reminder before it is due", async () => {
    const app = desk([payment]);
    await app.start();
    app.dismiss();
    app.handlers.connect();
    await app.advance(300);
    assert.equal(app.visible.length, 0);
    await app.advance(INTERVAL - 300);
    assert.equal(app.visible.length, 1);
});

test("new incoming payments reopen one reminder and update its count", async () => {
    const app = desk([payment]);
    await app.start();
    app.dismiss();
    app.setPayments(threePayments);
    app.handlers.virtual_payment_approval_changed();
    app.handlers.virtual_payment_approval_changed();
    await app.advance(300);
    assert.equal(app.visible.length, 1);
    assert.match(app.visible[0].html, /3 payments/);
    assert.equal(app.calls, 2);
});

test("partial approvals update the open summary without leaving duplicate cards", async () => {
    const app = desk(threePayments);
    await app.start();
    app.setPayments([payment]);
    app.handlers.virtual_payment_approval_changed();
    await app.advance(300);
    assert.equal(app.visible.length, 1);
    assert.match(app.visible[0].html, /Lassod HR has submitted a Payment/);
});

test("the timer works when realtime is unavailable", async () => {
    const app = desk([payment], { socket: false });
    await app.start();
    app.dismiss();
    await app.advance(INTERVAL);
    assert.equal(app.visible.length, 1);
});

test("loading after app_ready still shows the login reminder", async () => {
    const app = desk([payment], { started: true });
    app.handlers.document_ready();
    await app.advance(300);
    assert.equal(app.visible.length, 1);
});

test("reviewing a single payment opens its form", async () => {
    const app = desk([payment]);
    await app.start();
    app.review();
    assert.equal(JSON.stringify(app.routes[0]), '["Form","Virtual Payment","payment-1"]');
});

test("reviewing multiple payments opens the authorized draft queue", async () => {
    const app = desk(threePayments);
    await app.start();
    app.review();
    assert.equal(app.routes[0][0], "List");
    assert.equal(app.routes[0][1], "Virtual Payment");
    assert.equal(app.routes[0][2].docstatus, 0);
    assert.equal(JSON.stringify(app.routes[0][2].pin_verified_at), '["is","set"]');
});

test("many wallets are summarized once and wallet text is escaped", async () => {
    const app = desk([payment, { name: "other", wallet_name: "Another wallet" }]);
    await app.start();
    assert.match(app.visible[0].html, /2 payments from 2 wallets/);
    const malicious = desk([{ name: "unsafe", wallet_name: '<img src=x onerror="alert(1)">' }]);
    await malicious.start();
    assert.doesNotMatch(malicious.visible[0].html, /<img/);
    assert.match(malicious.visible[0].html, /&lt;img/);
});

test("failed requests retry without creating a false empty queue", async () => {
    const app = desk([payment]);
    app.setFailure(new Error("temporary connection failure"));
    await app.start();
    assert.equal(app.visible.length, 0);
    app.setFailure(null);
    await app.advance(60 * 1000);
    assert.equal(app.visible.length, 1);
    assert.equal(app.errors.length, 1);
});
