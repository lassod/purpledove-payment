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
- `purpledove_payment/public/css/payment_approval_notifications.bundle.css`, the card's
  responsive stylesheet, also registered in `app_include_css`.
- `purpledove_payment/notification_assets.py` and the `register_notification_assets`
  migration, which register the bundles in the site's explicit Desk includes and
  replace legacy payment-reminder URLs while preserving other applications' assets.

The versioned bundle prevents the one-year cache lifetime of the previous raw
JavaScript URL from retaining old startup code after future deployments.

From the live Frappe bench directory, after deploying the files:

```bash
bench build --app purpledove_payment
bench --site demo3.purpledove.net migrate
bench --site demo3.purpledove.net clear-cache
bench restart
```

This update requires the migration to run once so the site explicitly registers
the current notification bundles. It updates only this app's Desk asset entries
in site configuration and does not save payments or initiate bank transfers.

Running `bench migrate` by itself does not compile the JavaScript or stylesheet.
On 14 December, the live raw JavaScript matched commit `54c12c5`, while the
public asset manifest contained no notification bundle entries and the expected
built JavaScript/CSS URLs returned 404. This means source deployment and database
migration completed without the new web assets being published. The old yellow
alerts in the screenshot are not the new compact card.

Run the build in the bench serving demo3. If a build already ran in a separate
container or bench, ensure its generated assets and asset manifest are published
to the directory served by nginx. Then clear the site cache, restart the actual
web workers, and hard-refresh the browser. Restarting a different bench will not
update demo3's Desk asset includes.

After the build was published, a browser check showed the correct bundle in
`frappe.boot.assets_json` but `typeof frappe.purpledove_payment_approval_reminder`
returned `undefined`. The compiled asset existed without its controller running
on that page. The new registration migration addresses this by adding the current
bundle names to the site's explicit includes, independently of old cached app hooks.

The controller also retires native payment alerts identified by the old
`view-payments` action. It removes old visible payment cards and routes later calls
from legacy payment scripts through the new controller. Other Desk alerts retain
their normal behavior. Browser page restoration triggers a fresh approval check
as well as ordinary login and full page reload.

The screenshot also shows a separate branding error from `customized.js` calling
`frappe.ready` when that website-only helper is unavailable in Desk. A guarded
call is already present in the local customized checkout; that branding change
must be deployed through its own app. The notification reminder does not call
`frappe.ready`.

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
While authorized drafts remain awaiting approval, one **Action Required** card
should appear at the bottom right. It summarizes the pending count and provides
one Review payments action. Multiple payments from the same wallet are summarized
in one sentence instead of repeating the message for each payment.

The card appears on every login, even after the previous card was dismissed or
the bell entries were read. It stays visible until dismissed or all pending work
is addressed. Dismissing it hides the current card; unresolved work is checked
again 30 minutes after the last reminder. An already-visible card is not stacked
with another copy. A newly authorized payment can trigger an earlier reminder.
Every repeat fetches the current approval queue first, so completed payments are
excluded. Returning to a background tab also refreshes the queue and shows any
overdue reminder. No dismissal state is persisted across logins.

The notification bell retains its entries. Existing read bell entries are not
duplicated by reminders or by logging in again.

## Local validation

The asset build succeeded, all 24 reminder behavior tests passed for both the
source and compiled bundle, and all 17 backend notification and registration tests passed.
The live deployment has not been changed or verified by these local checks.
