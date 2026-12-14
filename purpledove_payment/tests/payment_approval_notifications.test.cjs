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

function desk(initialPayments = [], options = {}) {
    const handlers = {};
    const timers = new Map();
    const alerts = [];
    const routes = [];
    let payments = initialPayments;
    let nextTimer = 0;
    let calls = 0;
    const escape = (value) => String(value).replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
    runInNewContext(source, {
        document: {},
        console,
        $: () => ({
            on: (event, callback) => { handlers[event] = callback; },
            ready: (callback) => { handlers.document_ready = callback; },
        }),
        __: (text, args = []) => text.replace(/\{(\d+)\}/g, (_, n) => args[n]),
        setTimeout: (callback) => { timers.set(++nextTimer, callback); return nextTimer; },
        clearTimeout: (id) => timers.delete(id),
        frappe: {
            app: options.started ? {} : undefined,
            utils: { escape_html: escape },
            realtime: {
                on: (event, callback) => { handlers[event] = callback; },
                socket: options.socket === false ? undefined : {
                    on: (event, callback) => { handlers[event] = callback; },
                },
            },
            call: async () => { calls++; return { message: { payments } }; },
            show_alert: (message, seconds, actions) => {
                const alert = { message, seconds, actions, removed: false };
                alerts.push(alert);
                return { remove: () => { alert.removed = true; } };
            },
            set_route: (...args) => routes.push(args),
        },
    });
    return {
        alerts,
        routes,
        handlers,
        get calls() { return calls; },
        setPayments(value) { payments = value; },
        async flush() {
            const callbacks = [...timers.values()];
            timers.clear();
            for (const callback of callbacks) await callback();
        },
    };
}

const payment = { name: "payment-1", wallet_name: "Main Wallet" };

test("opening Desk shows the requested header, wallet message, and payment link", async () => {
    const app = desk([payment]);
    app.handlers.app_ready();
    await app.flush();
    assert.equal(app.alerts.length, 1);
    assert.equal(app.alerts[0].message.message, "Action Required");
    assert.match(app.alerts[0].message.subtitle, /Main Wallet has submitted a Payment, awaiting your approval/);
    assert.match(app.alerts[0].message.subtitle, /href="\/app\/virtual-payment\/payment-1"/);
});

test("an empty queue produces no alert", async () => {
    const app = desk();
    app.handlers.app_ready();
    await app.flush();
    assert.equal(app.alerts.length, 0);
});

test("login reminders work without a realtime socket", async () => {
    const app = desk([payment], { socket: false });
    assert.doesNotThrow(() => app.handlers.app_ready());
    await app.flush();
    assert.equal(app.calls, 1);
    assert.equal(app.alerts.length, 1);
});

test("loading the script after app_ready still checks pending payments", async () => {
    const app = desk([payment], { started: true });
    app.handlers.document_ready();
    await app.flush();
    assert.equal(app.calls, 1);
    assert.equal(app.alerts.length, 1);
});

test("ready and app_ready do not initialize the notification check twice", async () => {
    const app = desk([payment], { started: true });
    app.handlers.app_ready();
    await app.flush();
    app.handlers.document_ready();
    await app.flush();
    assert.equal(app.calls, 1);
});

test("approving the last payment removes the reminder", async () => {
    const app = desk([payment]);
    app.handlers.app_ready();
    await app.flush();
    app.setPayments([]);
    app.handlers.virtual_payment_approval_changed();
    await app.flush();
    assert.equal(app.alerts[0].removed, true);
    assert.equal(app.alerts.length, 1);
});

test("reconnection does not repeat an unchanged reminder", async () => {
    const app = desk([payment]);
    app.handlers.app_ready();
    await app.flush();
    app.handlers.connect();
    await app.flush();
    assert.equal(app.calls, 2);
    assert.equal(app.alerts.length, 1);
});

test("a new payment while online refreshes the reminder and bursts are debounced", async () => {
    const app = desk([payment]);
    app.handlers.app_ready();
    await app.flush();
    app.setPayments([payment, { name: "payment-2", wallet_name: "Second Wallet" }]);
    app.handlers.virtual_payment_approval_changed();
    app.handlers.virtual_payment_approval_changed();
    await app.flush();
    assert.equal(app.calls, 2);
    assert.equal(app.alerts[0].removed, true);
    assert.match(app.alerts[1].message.subtitle, /Second Wallet/);
});

test("view pending payments applies the authorization and draft filters", async () => {
    const app = desk([payment]);
    app.handlers.app_ready();
    await app.flush();
    let prevented = false;
    app.alerts[0].actions["view-payments"]({ preventDefault: () => { prevented = true; } });
    assert.equal(prevented, true);
    assert.equal(app.routes[0][0], "List");
    assert.equal(app.routes[0][1], "Virtual Payment");
    assert.equal(app.routes[0][2].docstatus, 0);
    assert.equal(JSON.stringify(app.routes[0][2].pin_verified_at), '["is","set"]');
});

test("large queues have a bounded preview and wallet text is escaped", async () => {
    const app = desk(Array.from({ length: 7 }, (_, index) => ({
        name: `payment-${index}`,
        wallet_name: '<img src=x onerror="alert(1)">',
    })));
    app.handlers.app_ready();
    await app.flush();
    const html = app.alerts[0].message.subtitle;
    assert.doesNotMatch(html, /<img/);
    assert.match(html, /&lt;img/);
    assert.match(html, /2 more payments awaiting approval/);
    assert.equal((html.match(/has submitted a Payment/g) || []).length, 5);
    assert.match(html, /View pending payments \(7\)/);
});
