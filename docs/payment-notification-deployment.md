# Payment approval notification deployment

## Confirmed live behavior

On 14 December 2026, the Finance Approver's authenticated call to
`purpledove_payment.payment_notifications.get_pending_payment_notifications`
returned payment `sknqka467f` and two other authorized drafts for Lassod HR.
The notification bell entries appeared. The browser's script list contained
no `payment_approval_notifications` asset, although the raw asset URL returned
HTTP 200. Realtime was available. The custom alert therefore needs its asset
included in the live Desk page; its absence is not a payment permission issue.

## Changes to deploy

Deploy the complete updated `purpledove_payment` app, including:

- `purpledove_payment/hooks.py`, which now includes the versioned notification bundle.
- `purpledove_payment/public/js/payment_approval_notifications.bundle.js`, the new bundle entry.
- `purpledove_payment/public/js/payment_approval_notifications.js`, which now initializes even
  if loaded after `app_ready`, and does not require a realtime socket for login reminders.

The versioned bundle prevents the one-year cache lifetime of the previous raw
JavaScript URL from retaining old startup code after future deployments.

From the live Frappe bench directory, after deploying the files:

```bash
bench build --app purpledove_payment
bench --site demo3.purpledove.net clear-cache
bench restart
```

This notification asset change does not require a database migration. If the
same deployment includes schema changes or other patches, run their migrations
as part of the normal deployment process.

## Verify on the live site

Check that the deployed hook registers the bundle:

```bash
bench --site demo3.purpledove.net execute frappe.get_hooks --kwargs '{"hook":"app_include_js","app_name":"purpledove_payment"}'
```

The result must include `payment_approval_notifications.bundle.js`. If it does
not, the updated `hooks.py` is not loaded in that bench. If it does but Desk still
omits the script, check that the restarted workers and the web server serve that
same bench and site.

Hard-refresh the Finance Approver's ERP page with Ctrl+Shift+R. In the browser
console, check:

```javascript
console.log([...document.scripts].map(s => s.src)
  .filter(src => src.includes('payment_approval_notifications')));
```

Expect a URL like
`/assets/purpledove_payment/dist/js/payment_approval_notifications.bundle.<hash>.js`.
While authorized drafts remain awaiting approval, an **Action Required** alert
should appear at the bottom right, with links to the pending payments. The
notification bell also retains its entries. Existing read bell entries are not
duplicated by logging in again.

## Local validation

The asset build succeeded, all 10 browser behavior tests passed for both the
source and compiled bundle, and all 12 backend notification tests passed.
The live deployment has not been changed or verified by these local checks.
