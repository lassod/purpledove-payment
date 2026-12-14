/* global frappe, __, $ */
(() => {
    let alert;
    let timer;
    let lastQueue;
    let loading = false;
    let reload = false;
    let initialized = false;

    function showPayments(payments) {
        const signature = JSON.stringify(payments);
        if (signature === lastQueue) return;
        lastQueue = signature;
        if (alert) alert.remove();
        if (!payments.length) return;

        const escape = frappe.utils.escape_html;
        const messages = payments.slice(0, 5).map((payment) => {
            const url = `/app/virtual-payment/${encodeURIComponent(payment.name)}`;
            const message = __("{0} has submitted a Payment, awaiting your approval", [
                payment.wallet_name,
            ]);
            return `<div class="mb-2"><a href="${url}">${escape(message)}</a></div>`;
        });
        if (payments.length > 5) {
            messages.push(`<div>${escape(__("{0} more payments awaiting approval", [payments.length - 5]))}</div>`);
        }
        messages.push(
            `<a href="/app/virtual-payment" data-action="view-payments">${escape(__("View pending payments ({0})", [payments.length]))}</a>`
        );
        // Frappe's standard Desk alerts appear at the bottom right.
        alert = frappe.show_alert(
            {
                message: __("Action Required"),
                subtitle: messages.join(""),
                indicator: "orange",
            },
            30,
            {
                "view-payments": (event) => {
                    event.preventDefault();
                    frappe.set_route("List", "Virtual Payment", {
                        docstatus: 0,
                        pin_verified_at: ["is", "set"],
                        virtual_wallet: ["is", "set"],
                    });
                },
            }
        );
    }

    async function refresh() {
        if (loading) {
            reload = true;
            return;
        }
        loading = true;
        try {
            const response = await frappe.call({
                method: "purpledove_payment.payment_notifications.get_pending_payment_notifications",
                type: "POST",
            });
            showPayments(response.message.payments);
        } catch (error) {
            console.error("Unable to load payment approval notifications", error);
        } finally {
            loading = false;
            if (reload) {
                reload = false;
                scheduleRefresh();
            }
        }
    }

    function scheduleRefresh() {
        clearTimeout(timer);
        timer = setTimeout(refresh, 300);
    }

    function initialize() {
        if (initialized) return;
        initialized = true;

        // Login reminders must work even if realtime has been disabled.
        if (frappe.realtime?.socket) {
            frappe.realtime.on("virtual_payment_approval_changed", scheduleRefresh);
            frappe.realtime.socket.on("connect", scheduleRefresh);
        }
        scheduleRefresh();
    }

    $(document).on("app_ready", initialize);
    $(document).ready(() => {
        // app_ready may have fired before a late-loaded asset was evaluated.
        if (frappe.app) initialize();
    });
})();
