from unittest import TestCase
from unittest.mock import patch

import frappe

from purpledove_payment import notification_assets


class TestNotificationAssets(TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        self.conf = frappe._dict()
        patch.object(frappe, "conf", self.conf).start()
        self.write = patch.object(notification_assets, "update_site_config", side_effect=self.update).start()

    def update(self, key, value):
        self.conf[key] = value

    def test_site_with_no_notification_hook_gets_both_bundles(self):
        notification_assets.ensure_notification_assets()

        self.assertEqual(self.conf.app_include_js, ["payment_approval_notifications.bundle.js"])
        self.assertEqual(self.conf.app_include_css, ["payment_approval_notifications.bundle.css"])

    def test_legacy_and_pinned_hashes_are_replaced_without_removing_other_assets(self):
        self.conf.app_include_js = [
            "/assets/customized/js/customized.js",
            "/assets/purpledove_payment/js/payment_approval_notifications.js?v=old",
            "/assets/purpledove_payment/dist/js/payment_approval_notifications.bundle.OLD.js",
            "payment_approval_notifications.bundle.js",
        ]
        self.conf.app_include_css = [
            "/assets/customized/css/customized.css",
            "/assets/purpledove_payment/dist/css/payment_approval_notifications.bundle.OLD.css",
        ]

        notification_assets.ensure_notification_assets()

        self.assertEqual(self.conf.app_include_js, [
            "/assets/customized/js/customized.js", "payment_approval_notifications.bundle.js",
        ])
        self.assertEqual(self.conf.app_include_css, [
            "/assets/customized/css/customized.css", "payment_approval_notifications.bundle.css",
        ])

    def test_single_string_configuration_is_preserved_as_an_entry(self):
        self.conf.app_include_js = "/assets/other/js/other.js"

        notification_assets.ensure_notification_assets()

        self.assertEqual(self.conf.app_include_js, [
            "/assets/other/js/other.js", "payment_approval_notifications.bundle.js",
        ])

    def test_repeated_registration_does_not_duplicate_or_rewrite_configuration(self):
        notification_assets.ensure_notification_assets()
        self.write.reset_mock()

        notification_assets.ensure_notification_assets()

        self.write.assert_not_called()

    def test_uninstall_removes_only_payment_notification_assets(self):
        self.conf.app_include_js = ["other.js", "payment_approval_notifications.bundle.js"]
        self.conf.app_include_css = ["other.css", "payment_approval_notifications.bundle.css"]

        notification_assets.remove_notification_assets()

        self.assertEqual(self.conf.app_include_js, ["other.js"])
        self.assertEqual(self.conf.app_include_css, ["other.css"])
