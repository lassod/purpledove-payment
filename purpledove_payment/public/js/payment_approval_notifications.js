/* global frappe, __, $ */
(() => {
    const SINGLETON = "purpledove_payment_approval_reminder";
    const CARD_ID = "pd-payment-approval-reminder";
    const REMINDER_INTERVAL = 30 * 60 * 1000;
    if (frappe[SINGLETON]) return;

    let card;
    let refreshTimer;
    let reminderTimer;
    let scheduledForce = false;
    let loading = false;
    let refreshAgain = false;
    let forceAgain = false;
    let initialized = false;
    let nextReminderAt = 0;
    let knownPayments = new Set();
    let currentPayments = [];
    let renderedQueue;

    function removeLegacyCards() {
        // Match only our previous payment-reminder action, not other Desk alerts.
        $("#alert-container .desk-alert").has('[data-action="view-payments"]').remove();
    }

    function removeCard() {
        $(`#${CARD_ID}`).remove();
        card = null;
        renderedQueue = null;
    }

    function summary(payments) {
        const wallets = [...new Set(payments.map((payment) => payment.wallet_name))];
        if (payments.length === 1) {
            return __("{0} has submitted a Payment, awaiting your approval", [wallets[0]]);
        }
        if (wallets.length === 1) {
            return __("{0} has {1} payments awaiting your approval.", [wallets[0], payments.length]);
        }
        return __("You have {0} payments from {1} wallets awaiting approval.", [
            payments.length, wallets.length,
        ]);
    }

    function renderCard(payments) {
        // A fixed DOM id and shared controller keep raw/bundled asset loads
        // and repeated Desk startup events from stacking duplicate reminders.
        removeCard();
        const escape = frappe.utils.escape_html;
        const label = payments.length === 1 ? __("Review payment") : __("Review payments");
        const href = payments.length === 1
            ? `/app/virtual-payment/${encodeURIComponent(payments[0].name)}`
            : "/app/virtual-payment";
        card = $(`
            <aside id="${CARD_ID}" class="pd-payment-reminder" role="status"
                aria-live="polite" aria-atomic="true" aria-labelledby="pd-payment-reminder-title">
                <div class="pd-payment-reminder__icon" aria-hidden="true">
                    ${frappe.utils.icon("solid-warning", "md")}
                </div>
                <div class="pd-payment-reminder__content">
                    <div id="pd-payment-reminder-title" class="pd-payment-reminder__title">
                        ${escape(__("Action Required"))}
                    </div>
                    <p class="pd-payment-reminder__message">${escape(summary(payments))}</p>
                    <a href="${href}" class="btn btn-primary btn-sm pd-payment-reminder__review"
                        data-action="review-payments">${escape(label)}</a>
                </div>
                <button type="button" class="pd-payment-reminder__close"
                    data-action="dismiss-reminder" aria-label="${escape(__("Dismiss reminder"))}">
                    ${frappe.utils.icon("close", "sm")}
                </button>
            </aside>
        `);
        card.on("click", '[data-action="dismiss-reminder"]', () => removeCard());
        card.on("click", '[data-action="review-payments"]', (event) => {
            event.preventDefault();
            if (currentPayments.length === 1) {
                frappe.set_route("Form", "Virtual Payment", currentPayments[0].name);
            } else {
                frappe.set_route("List", "Virtual Payment", {
                    docstatus: 0,
                    pin_verified_at: ["is", "set"],
                    virtual_wallet: ["is", "set"],
                });
            }
        });
        card.appendTo(document.body);
        renderedQueue = JSON.stringify(payments);
    }

    function scheduleReminder() {
        clearTimeout(reminderTimer);
        const delay = nextReminderAt
            ? Math.max(1000, nextReminderAt - Date.now())
            : REMINDER_INTERVAL;
        reminderTimer = setTimeout(() => refresh(true), delay);
    }

    function showPayments(payments, force) {
        removeLegacyCards();
        const now = Date.now();
        const hasNewPayment = payments.some((payment) => !knownPayments.has(payment.name));
        const due = !nextReminderAt || now >= nextReminderAt;
        currentPayments = payments;
        knownPayments = new Set(payments.map((payment) => payment.name));

        if (!payments.length) {
            removeCard();
            nextReminderAt = 0;
        } else if (force || hasNewPayment || due) {
            if (!card || renderedQueue !== JSON.stringify(payments)) renderCard(payments);
            nextReminderAt = now + REMINDER_INTERVAL;
        } else if (card && renderedQueue !== JSON.stringify(payments)) {
            renderCard(payments);
        }
        scheduleReminder();
    }

    async function refresh(force = false) {
        if (frappe.session?.user === "Guest") {
            removeCard();
            knownPayments.clear();
            nextReminderAt = 0;
            clearTimeout(reminderTimer);
            return;
        }
        if (loading) {
            refreshAgain = true;
            forceAgain ||= force;
            return;
        }
        loading = true;
        const requestUser = frappe.session?.user;
        try {
            const response = await frappe.call({
                method: "purpledove_payment.payment_notifications.get_pending_payment_notifications",
                type: "POST",
            });
            if (requestUser !== frappe.session?.user) {
                scheduleRefresh(true);
                return;
            }
            if (!Array.isArray(response.message?.payments)) {
                throw new Error("Invalid payment approval notification response");
            }
            showPayments(response.message.payments, force);
        } catch (error) {
            console.error("Unable to load payment approval notifications", error);
            clearTimeout(reminderTimer);
            reminderTimer = setTimeout(() => refresh(force), 60 * 1000);
        } finally {
            loading = false;
            if (refreshAgain) {
                const forceNext = forceAgain;
                refreshAgain = forceAgain = false;
                scheduleRefresh(forceNext);
            }
        }
    }

    function scheduleRefresh(force = false) {
        scheduledForce ||= force;
        clearTimeout(refreshTimer);
        refreshTimer = setTimeout(() => {
            const forceNext = scheduledForce;
            scheduledForce = false;
            return refresh(forceNext);
        }, 300);
    }

    function initialize() {
        removeLegacyCards();
        if (!initialized) {
            initialized = true;
            if (frappe.realtime?.socket) {
                frappe.realtime.on("virtual_payment_approval_changed", () => scheduleRefresh());
                frappe.realtime.socket.on("connect", () => scheduleRefresh());
            }
            if (typeof frappe.realtime?.on === "function") {
                frappe.realtime.on("virtual_payment_payment_success", (data) => {
                    const title = frappe.utils.escape_html(data?.title || __("Payment Successful"));
                    const message = frappe.utils.escape_html(data?.message || "");
                    if (!message) return;
                    frappe.show_alert({
                        message: `<b>${title}</b><br>${message}`,
                        indicator: "green",
                    }, 10);
                });
            }
            $(document).on("visibilitychange", () => {
                if (document.visibilityState === "visible") scheduleRefresh();
            });
        }
        // Every Desk login/startup shows pending work again, even if the user
        // dismissed it earlier or has read the corresponding bell entries.
        scheduleRefresh(true);
    }

    frappe[SINGLETON] = { refresh: () => scheduleRefresh(true) };
    // An old raw asset or Client Script can still be present alongside the new
    // bundle. Redirect its payment alerts through this one controller.
    const originalShowAlert = frappe.show_alert;
    if (typeof originalShowAlert === "function") {
        frappe.show_alert = function (message, ...args) {
            const subtitle = message && typeof message === "object" ? message.subtitle : null;
            if (typeof subtitle === "string"
                && subtitle.includes('data-action="view-payments"')
                && subtitle.includes("/app/virtual-payment")) {
                scheduleRefresh();
                return $("<div>");
            }
            return originalShowAlert.call(this, message, ...args);
        };
    }
    $(document).on("app_ready", initialize);
    $(document).ready(() => {
        if (frappe.app && !initialized) initialize();
    });
    window.addEventListener("pageshow", (event) => {
        if (event.persisted && frappe.app) initialize();
    });
})();
