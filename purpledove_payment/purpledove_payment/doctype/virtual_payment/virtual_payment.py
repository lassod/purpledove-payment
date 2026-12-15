# Copyright (c) 2025, Ejiroghene Douglas Dominic and contributors
# For license information, please see license.txt

import os
import json
import time
import requests
import frappe
from frappe.model.document import Document
from frappe.utils import get_site_name, flt, fmt_money, now_datetime

# Load environment variables from .env file
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # If dotenv is not available, continue without it
    pass


class VirtualPayment(Document):
    """Virtual Payment document for processing bank transfers"""
    
    # API Configuration (BuyPower MFB)
    # Override per-site in site_config.json via "buypower_base_url" if you
    # need to point at a different environment.
    DEFAULT_BASE_URL = "https://api.buypowermfb.net"
    REQUEST_TIMEOUT = 30
    MAX_RETRIES = 3
    RETRY_DELAYS = [2, 5, 10]

    def __init__(self, *args, **kwargs):
        """Initialize the VirtualPayment document"""
        super().__init__(*args, **kwargs)

    def validate(self):
        # docstatus remains the source of truth; this field is for display/filtering.
        self.status = "Submitted" if self.docstatus == 1 else "Draft"

    def before_cancel(self):
        self.status = "Cancelled"

    def _get_base_url(self):
        """Resolve the BuyPower MFB base URL (configurable per-site)."""
        base = (
            frappe.conf.get("buypower_base_url")
            or os.environ.get("BP_BASE")
            or self.DEFAULT_BASE_URL
        )
        return base.rstrip("/")

    def _generate_reference(self):
        """Generate an idempotency reference for a transfer."""
        import random
        from frappe.utils import now_datetime
        ts = now_datetime().strftime("%Y%m%d%H%M%S")
        suffix = (self.name or "VP").replace(" ", "")
        return f"PDP-{suffix}-{ts}-{random.randint(1000, 9999)}"
    
    def _get_bearer_token(self):
        """Get bearer token — checks env vars, .env file, then frappe.conf."""
        token = (
            os.environ.get('BUYPOWER_TOKEN')
            or os.environ.get('BP_TOKEN')
            or frappe.conf.get('buypower_token')
            or os.environ.get('LIVE_TOKEN')
            or os.environ.get('PAYABLE_LIVE_TOKEN')
            or getattr(frappe.conf, 'live_token', None)
            or frappe.conf.get('LIVE_TOKEN')
            or frappe.conf.get('TOKEN')
        )
        if token:
            return token.strip()

        # .env file fallback — same paths as virtual_wallet
        try:
            possible_paths = [
                os.path.join(os.getcwd(), 'sites', '.env'),
                os.path.join(os.path.dirname(os.getcwd()), 'sites', '.env'),
                os.path.join(os.getcwd(), '.env'),
                os.path.join(os.path.dirname(os.getcwd()), '.env'),
            ]
            for path in possible_paths:
                if os.path.exists(path):
                    with open(path, 'r') as f:
                        for line in f:
                            line = line.strip()
                            if line and not line.startswith('#') and '=' in line:
                                k, v = line.split('=', 1)
                                os.environ[k.strip()] = v.strip().strip('"\'')
                    token = os.environ.get('BUYPOWER_TOKEN') or os.environ.get('BP_TOKEN') or os.environ.get('LIVE_TOKEN')
                    if token:
                        return token.strip()
                    break
        except Exception as e:
            frappe.log_error(message=str(e), title="VirtualPayment .env load error")

        frappe.log_error(message="Bearer token not found in env vars or .env file", title="Token Configuration Error")
        return None
    
    def _get_bank_code(self, bank_name):
        """
        Get bank code from bank name
        
        Args:
            bank_name: Name of the bank
            
        Returns:
            str: Bank code
            
        Raises:
            ValueError: If bank code not found
        """
        try:
            bank_doc = frappe.get_doc("BanksB", bank_name)
            if not bank_doc or not bank_doc.bank_code:
                raise ValueError(f"Bank code not found for: {bank_name}")
            return bank_doc.bank_code
        except Exception as e:
            frappe.log_error(message=f"Error retrieving bank info: {str(e)}", title="Bank Retrieval Error")
            raise
    
    # ========== Wallet Management ==========
    
    
    # ========== Bank Verification ==========
    
    @frappe.whitelist(allow_guest=True, xss_safe=True)
    def process_bank_verification(self):
        """
        Process bank account verification using Payable Africa API
        
        Returns:
            dict: Verification result with account details
        """
        try:
            # Clear existing account name
            doc = frappe.get_doc(self.doctype, self.name)
            doc.db_set('destination_account_name', '', commit=True)
            
            # Get bearer token
            bearer_token = self._get_bearer_token()
            if not bearer_token:
                return {
                    "success": False,
                    "error": "Bearer token not found. Please contact administrator."
                }
            
            # Validate inputs
            if not all([hasattr(self, 'destination_bank'), 
                       hasattr(self, 'destination_account_number')]):
                return {
                    "success": False,
                    "error": "Bank and account number are required"
                }
            
            # Get bank code
            try:
                bank_code = self._get_bank_code(self.destination_bank)
            except Exception:
                return {
                    "success": False,
                    "error": "Unable to retrieve bank information"
                }
            
            # Validate account number
            account_number = str(self.destination_account_number)
            if len(account_number) < 10:
                return {
                    "success": False,
                    "error": "Invalid account number format"
                }
            
            # Make API request
            return self._verify_bank_account(bearer_token, bank_code, account_number, doc)
            
        except Exception as e:
            frappe.log_error(message=f"Bank verification error: {str(e)}", title="Verification Process Error")
            return {
                "success": False,
                "error": f"Verification error: {str(e)}"
            }
    
    def _verify_bank_account(self, bearer_token, bank_code, account_number, doc):
        """Make bank verification API request (BuyPower MFB name enquiry)"""
        url = f"{self._get_base_url()}/v2/banking/accounts/resolve"
        headers = {
            "Authorization": f"Bearer {bearer_token}",
            "Content-Type": "application/json",
        }
        params = {
            "bankCode": bank_code,
            "accountNumber": account_number
        }
        
        try:
            response = requests.get(url, headers=headers, params=params)
            
            if response.status_code == 200:
                response_data = response.json()
                data = response_data.get('data', {})
                account_name = data.get('accountName', '').strip()
                bank_name = data.get('bankName', '').strip()
                
                if not account_name:
                    return {
                        "success": False,
                        "error": "Unable to retrieve account name"
                    }
                
                # Update document
                doc.db_set('destination_account_name', account_name, commit=True)
                
                # Notify clients
                frappe.publish_realtime(
                    'refresh_field',
                    {
                        'doctype': self.doctype,
                        'name': self.name,
                        'fieldname': 'destination_account_name'
                    }
                )
                
                return {
                    "success": True,
                    "message": "Account verification completed successfully.",
                    "account_name": account_name,
                    "bank_name": bank_name
                }
            else:
                frappe.log_error(message=f"Verification failed: {response.text}", title="Bank Verification API Error")
                return {
                    "success": False,
                    "error": f"Verification failed with status code {response.status_code}"
                }
                
        except requests.RequestException as e:
            frappe.log_error(message=f"API request error: {str(e)}", title="Network Error")
            return {
                "success": False,
                "error": "Network error occurred during verification"
            }
    
    # ========== Payment Processing ==========

    @frappe.whitelist(allow_guest=True, xss_safe=True)
    def authorize_payment(self, transaction_pin=None, virtual_wallet=None):
        """
        Verify the transaction PIN and save this payment as a DRAFT.

        No transfer happens here. The money only moves when a user with the
        Finance Approver role submits the document (see on_submit -> execute_payment).

        Args:
            transaction_pin: PIN for transaction authorization
            virtual_wallet: Selected virtual wallet for the payment

        Returns:
            dict: Authorization result
        """
        try:
            # Use the provided virtual wallet or fall back to the first available
            if virtual_wallet:
                payment_wallet = virtual_wallet
            else:
                wallet_list = frappe.get_list("Virtual Wallet", limit=1)
                if not wallet_list:
                    return {
                        "success": False,
                        "error": "No virtual wallets found. Please create a virtual wallet first."
                    }
                payment_wallet = wallet_list[0].name

            # The beneficiary must have been verified before authorization
            if not self.destination_account_name:
                return {
                    "success": False,
                    "error": (
                        "Destination account has not been verified yet. "
                        "Save the payment first so the account name can be verified, then try again."
                    )
                }

            # Step 1: Verify transaction PIN first
            if not transaction_pin:
                return {
                    "success": False,
                    "error": "Transaction PIN is required for payment authorization"
                }

            pin_verification = self.verify_transaction_pin(payment_wallet, transaction_pin)
            if not pin_verification["success"]:
                return pin_verification

            # Step 2: Validate balance early so obviously unpayable drafts
            # are rejected at authorization time
            validation_result = self.validate_balance_for_wallet(payment_wallet)
            if not validation_result["success"]:
                return validation_result

            # Step 3: Stamp the authorization and save as draft.
            # docstatus stays 0 (Draft) — the transfer only happens on submit.
            self.virtual_wallet = payment_wallet
            self.pin_verified_by = frappe.session.user
            self.pin_verified_at = now_datetime()
            self.save()

            return {
                "success": True,
                "message": (
                    f"Payment authorized and saved as DRAFT for {fmt_money(flt(self.amount), currency='NGN')} "
                    f"from virtual wallet {payment_wallet}. "
                    "It will only be executed when a Finance Approver submits it."
                ),
                "wallet_used": payment_wallet,
                "docstatus": self.docstatus
            }

        except Exception as e:
            frappe.log_error(message=f"Payment Authorization Error: {str(e)}", title="VirtualPayment Authorization Error")
            return {
                "success": False,
                "error": f"Authorization error: {str(e)}"
            }

    def before_submit(self):
        """Enforce approval even when custom permissions allow other roles to submit."""
        if "Finance Approver" not in frappe.get_roles(frappe.session.user):
            frappe.throw(
                "Only a Finance Approver can submit this payment and release the funds.",
                frappe.PermissionError,
            )

    def on_submit(self):
        """
        Execute the actual transfer. This is the only path that moves money.

        Submit is restricted to roles with submit permission on this doctype
        (Finance Approver), with an explicit role check in before_submit.
        If the transfer fails, raising here rolls the whole
        submit back, so the document stays a Draft and can be retried.
        """
        if not self.virtual_wallet or not self.pin_verified_at:
            frappe.throw(
                "This payment was never authorized with a transaction PIN, "
                "so it cannot be submitted. Complete the payment authorization flow first."
            )

        result = self.execute_payment()
        if not result.get("success"):
            # Roll the submit back — document remains a Draft
            frappe.throw(
                f"Transfer failed, so the payment remains a draft. Reason: {result.get('error')}"
            )

    def execute_payment(self):
        """
        Execute the actual transfer via BuyPower MFB. Called ONLY from on_submit.

        Re-validates the wallet balance at submit time (the balance may have
        changed since the draft was authorized), then performs the transfer,
        updates the wallet balance and creates the Transaction History record.

        Returns:
            dict: {"success": bool, ...} — a False result makes on_submit throw
            and keeps the document as a draft.
        """
        payment_wallet = self.virtual_wallet

        # Step 1: Re-validate balance for the authorized wallet at submit time
        validation_result = self.validate_balance_for_wallet(payment_wallet)
        if not validation_result["success"]:
            return validation_result

        current_balance = validation_result["current_balance"]
        payment_amount = validation_result["payment_amount"]
        wallet_doc = validation_result["wallet_doc"]
        account_number = validation_result["account_number"]

        # Step 2: Get bearer token
        bearer_token = self._get_bearer_token()
        if not bearer_token:
            return {"success": False, "error": "Bearer token not found"}

        # Step 3: Get bank code
        try:
            bank_code = self._get_bank_code(self.destination_bank)
        except Exception:
            return {"success": False, "error": "Bank code not found"}

        # Step 4: Process payment
        payment_result = self._process_payment_request(
            bearer_token, bank_code, payment_amount, account_number
        )

        if not payment_result["success"]:
            return payment_result

        # Step 5: Update virtual wallet balance
        new_balance = self._update_specific_wallet_balance(
            wallet_doc, current_balance, payment_amount
        )

        # Step 6: Create transaction history record
        # BuyPower MFB returns "reference" (fallback to legacy key).
        transaction_ref = (
            payment_result["response_data"].get("reference")
            or payment_result["response_data"].get("transactionReference")
        )
        if transaction_ref:
            # Save transaction reference to document
            doc = frappe.get_doc(self.doctype, self.name)
            doc.db_set('transaction_reference', transaction_ref, commit=True)

            # The BuyPower transfer response does not echo the source, so
            # record the paying wallet's account number ourselves. This is
            # what the webhook uses to reverse balance on a failed transfer.
            response_data = payment_result["response_data"]
            response_data.setdefault("source", {})["accountNumber"] = account_number

            # Create transaction history record. The transfer has already been
            # accepted at this point, so a history failure must NOT fail the
            # submit (the daily reconciliation and webhooks recover the drift).
            try:
                from purpledove_payment.purpledove_payment.doctype.transaction_history.transaction_history import TransactionHistory
                TransactionHistory.create_transaction_record(
                    response_data,
                    self.name
                )
            except Exception as e:
                frappe.log_error(
                    message=f"Transfer {transaction_ref} succeeded but Transaction History could not be created: {str(e)}",
                    title="VirtualPayment History Error",
                )

        # Authorization now only saves a draft. The initiating user needs a
        # separate confirmation when the Finance Approver actually releases
        # the funds, including the balance after this successful transfer.
        try:
            from purpledove_payment.payment_notifications import notify_payment_success

            notify_payment_success(self, payment_amount, new_balance)
        except Exception:
            # Notification delivery must not fail an already completed transfer.
            frappe.log_error(
                message=f"Could not send payment success notification for {self.name}",
                title="VirtualPayment Success Notification Error",
            )

        return {
            "success": True,
            "message": (
                f"Transfer of {fmt_money(payment_amount, currency='NGN')} completed successfully from virtual wallet {payment_wallet}. "
                f"New balance: {fmt_money(new_balance, currency='NGN')}"
            ),
            "new_balance": new_balance,
            "transaction_data": payment_result["response_data"],
            "wallet_used": payment_wallet
        }
    
    def validate_balance_for_wallet(self, wallet_name):
        """
        Validate balance for a specific virtual wallet
        
        Args:
            wallet_name: Name of the virtual wallet to validate
            
        Returns:
            dict: Validation result with virtual wallet information
        """
        try:
            # Get the specific virtual wallet document
            wallet_doc = frappe.get_doc("Virtual Wallet", wallet_name)
            
            if not wallet_doc:
                return {
                    "success": False,
                    "error": f"Virtual wallet {wallet_name} not found"
                }

            # Refresh the live balance from BuyPower MFB before validating.
            # Fail CLOSED: paying against a stale local balance has already
            # caused silent drift, so refuse the payment if the refresh fails.
            try:
                refresh_result = wallet_doc.fetch_remote_balance(update=True) or {}
                wallet_doc.reload()
                if not refresh_result.get("success"):
                    raise RuntimeError(refresh_result.get("error") or "unknown error")
            except Exception as e:
                frappe.log_error(
                    message=f"Live balance refresh failed for wallet {wallet_name}: {e}",
                    title="Wallet Balance Refresh Failed",
                )
                return {
                    "success": False,
                    "error": (
                        "Could not verify the live wallet balance with BuyPower MFB, "
                        f"so the payment was not processed. Please try again shortly. ({e})"
                    ),
                }

            # Get virtual wallet balance from the balance field
            current_balance = flt(wallet_doc.balance or 0.0)
                
            payment_amount = flt(self.amount or 0.0)
            
            # Validate payment amount
            if payment_amount <= 0:
                return {
                    "success": False,
                    "error": "Payment amount must be greater than zero."
                }
            
            # Check sufficient funds
            if payment_amount > current_balance:
                return {
                    "success": False,
                    "error": (
                        f"Insufficient Funds in virtual wallet {wallet_name}. "
                        f"Current balance is {fmt_money(current_balance, currency='NGN')}, "
                        f"but you are trying to transfer {fmt_money(payment_amount, currency='NGN')}. "
                        f"Please top up your virtual wallet or reduce the transfer amount."
                    )
                }
            
            # Payment must be debited from the wallet's own reserved account,
            # not from a shared collection/settlement account.
            account_number = wallet_doc.account_number
            if not account_number:
                return {
                    "success": False,
                    "error": (
                        f"Virtual wallet {wallet_name} has no account number. "
                        f"Cannot process payment from this wallet."
                    )
                }

            return {
                "success": True,
                "current_balance": current_balance,
                "payment_amount": payment_amount,
                "wallet_doc": wallet_doc,
                "account_number": account_number
            }
            
        except Exception as e:
            frappe.log_error(message=f"Error validating virtual wallet balance: {str(e)}", title="Virtual Wallet Validation Error")
            return {
                "success": False,
                "error": f"Error validating virtual wallet balance: {str(e)}"
            }
    
    def _update_specific_wallet_balance(self, wallet_doc, current_balance, payment_amount):
        """Update balance for a specific virtual wallet after successful payment"""
        try:
            new_balance = flt(current_balance - payment_amount, 2)
            wallet_doc.db_set("balance", new_balance, commit=True)

            frappe.logger().info(f"Virtual wallet balance updated: {current_balance} -> {new_balance}")
            return new_balance

        except Exception as e:
            frappe.log_error(message=f"Error updating wallet balance: {str(e)}", title="Wallet Balance Update Error")
            raise Exception(f"Payment processed but failed to update wallet balance: {str(e)}")
    
    def _process_payment_request(self, bearer_token, bank_code, payment_amount, account_number):
        """Process the payment API request with retry logic"""
        headers = {
            "Authorization": f"Bearer {bearer_token}",
            "Content-Type": "application/json",
        }
        
        # Get bank code - try from field first, then from bank document
        destination_bank_code = self.destination_bank_code
        frappe.logger().info(f"Initial destination_bank_code from field: {destination_bank_code}")
        
        if not destination_bank_code and self.destination_bank:
            try:
                frappe.logger().info(f"Fetching bank code for bank: {self.destination_bank}")
                destination_bank_code = self._get_bank_code(self.destination_bank)
                frappe.logger().info(f"Retrieved bank code: {destination_bank_code}")
                
                # Update the field for future reference
                self.destination_bank_code = destination_bank_code
                
            except Exception as e:
                frappe.log_error(message=f"Could not get bank code for '{self.destination_bank}': {str(e)}", title="Bank Code Error")
                frappe.logger().error(f"Bank code retrieval failed: {str(e)}")
        
        # Source account must be the paying wallet's own reserved account.
        # `account_number` is resolved from the selected Virtual Wallet in
        # validate_balance_for_wallet(). Never fall back to a shared
        # collection/settlement account.
        source_account = account_number or self.source_account_number
        if not source_account:
            return {
                "success": False,
                "error": "Source wallet account number not found. Cannot process payment."
            }
        
        # BuyPower MFB transfer payload (verified correct 2026-06-23).
        #
        # This merchant is a "wallet group": collection-account transfers are
        # disabled ("Collection-account transfers are disabled for wallet
        # groups. Transfer from an individual wallet account instead."), so
        # payouts use source.type "wallet" with the wallet's accountNumber.
        # BuyPower's schema accepts ONLY {type, accountNumber} for a wallet
        # source (balance/exchangeRef/reference/walletId are all rejected with
        # 400), and our accountNumber correctly resolves the wallet (an
        # over-balance amount returns "Insufficient wallet balance").
        #
        # KNOWN BLOCKER (BuyPower-side, not a payload bug): for affordable
        # amounts this still returns HTTP 500 "Failed to fund wallet account
        # from collection account: The Following Parameters Contain Errors".
        # The wallet's tracked balance is not in a payable state (the pooled
        # collection balance reads 0), so BuyPower cannot fund the payout.
        # Resolution requires BuyPower enabling wallet payout / settling wallet
        # funds for this wallet group. No client-side payload change fixes it.
        reference = self.transaction_reference or self._generate_reference()
        narration = (str(self.narration) if self.narration else "Payment Transfer")[:50]

        post_data = {
            "source": {
                "type": "wallet",
                "accountNumber": str(source_account),
            },
            "destination": {
                "bankCode": str(destination_bank_code) if destination_bank_code else "",
                "accountNumber": str(self.destination_account_number) if self.destination_account_number else "",
            },
            "amount": {
                # BuyPower MFB expects a POSITIVE INTEGER amount in naira.
                # self.amount is already in naira; the API rejects float values
                # (that was the original "Parameters Contain Errors" cause).
                "value": int(round(float(self.amount))) if self.amount else 0,
                "currency": "NGN",
            },
            "narration": narration,
            "reference": reference,
            # Stamp the originating site so the central admin webhook can route
            # transfer.* events back to the correct site.
            "metadata": {
                "site": getattr(frappe.local, "site", "") or "",
                "source_account_number": str(source_account),
                "virtual_payment": self.name,
            },
        }

        # Validate request data and log any issues
        validation_errors = []
        if not destination_bank_code:
            validation_errors.append("destination_bank_code is missing or could not be retrieved")
        if not self.destination_account_number:
            validation_errors.append("destination_account_number is missing") 
        if not self.amount or self.amount <= 0:
            validation_errors.append(f"amount is invalid: {self.amount}")
        if len(str(self.destination_account_number)) != 10 if self.destination_account_number else True:
            validation_errors.append(f"destination_account_number should be 10 digits: {self.destination_account_number}")
            
        if validation_errors:
            error_msg = "Request validation failed: " + ", ".join(validation_errors)
            frappe.log_error(message=f"{error_msg}\nRequest data: {post_data}\nForm data: destination_bank={self.destination_bank}, destination_bank_code={self.destination_bank_code}, destination_account_number={self.destination_account_number}, amount={self.amount}, narration={self.narration}", title="Payment Validation Error")
            frappe.logger().error(error_msg)
            return {"success": False, "error": error_msg}
        
        url = f"{self._get_base_url()}/v2/transfers"
        
        # Enhanced logging for debugging 502 errors
        frappe.logger().info("=== PAYMENT REQUEST DEBUG INFO ===")
        frappe.logger().info(f"URL: {url}")
        frappe.logger().info("Bearer token present: yes")
        frappe.logger().info(f"Request payload: {json.dumps(post_data, indent=2)}")
        
        frappe.logger().info("=== END DEBUG INFO ===")
        
        # Validate that all required fields have valid values
        if not all([
            destination_bank_code,
            self.destination_account_number,
            self.amount and self.amount > 0,
            source_account
        ]):
            missing_fields = []
            if not destination_bank_code: missing_fields.append("destinationBankCode")
            if not self.destination_account_number: missing_fields.append("destinationAccountNumber")
            if not self.amount or self.amount <= 0: missing_fields.append("amount")
            if not source_account: missing_fields.append("sourceAccountNumber")
            
            return {
                "success": False, 
                "error": f"Missing or invalid required fields: {', '.join(missing_fields)}"
            }
        
        for attempt in range(self.MAX_RETRIES):
            try:
                response = requests.post(
                    url, headers=headers, json=post_data
                )
                
                frappe.logger().info(f"Response status: {response.status_code}")
                frappe.logger().info(f"Response content: {response.text}")
                
                result = self._handle_payment_response(response, attempt)
                
                if result.get("retry"):
                    time.sleep(self.RETRY_DELAYS[attempt])
                    continue
                    
                return result
                
            except requests.exceptions.Timeout:
                if attempt < self.MAX_RETRIES - 1:
                    time.sleep(self.RETRY_DELAYS[attempt])
                    continue
                return {"success": False, "error": "Payment request timed out"}
                
            except requests.exceptions.ConnectionError as e:
                frappe.log_error(message=f"Connection error on attempt {attempt + 1}: {str(e)}", title="Payment Connection Error")
                if attempt < self.MAX_RETRIES - 1:
                    time.sleep(self.RETRY_DELAYS[attempt])
                    continue
                return {"success": False, "error": f"Connection error occurred: {str(e)}"}
                
            except requests.RequestException as e:
                frappe.log_error(message=f"Request error on attempt {attempt + 1}: {str(e)}", title="Payment Request Error")
                if attempt < self.MAX_RETRIES - 1:
                    time.sleep(self.RETRY_DELAYS[attempt])
                    continue
                return {"success": False, "error": f"Network error occurred: {str(e)}"}
        
        return {"success": False, "error": "Max retries exceeded"}
    
    def _handle_payment_response(self, response, attempt):
        """Handle payment API response"""
        if response.status_code in (200, 201):
            try:
                response_json = response.json()
                response_data = response_json.get("data", response_json)
                # BuyPower transfer status: pending | paid | failed.
                # pending/paid are both accepted (async finalization via webhook).
                tx_status = str(response_data.get("status", "")).lower()
                if tx_status == "failed":
                    msg = response_json.get("message") or "Transfer failed"
                    frappe.log_error(message=f"Transfer failed: {response.text}", title="Payment Failed")
                    return {"success": False, "error": msg, "response_data": response_data}
                frappe.logger().info(
                    f"Transfer accepted: ref={response_data.get('reference')} status={tx_status}"
                )
                return {"success": True, "response_data": response_data}
            except json.JSONDecodeError as e:
                frappe.log_error(message=f"Invalid JSON in successful response: {response.text}", title="Payment JSON Error")
                return {"success": False, "error": "Invalid response format from payment gateway"}
        
        elif response.status_code == 502 and attempt < self.MAX_RETRIES - 1:
            frappe.logger().warning(f"502 error on attempt {attempt + 1}, will retry")
            return {"retry": True}
        
        else:
            error_message = f"Payment failed with status {response.status_code}"
            error_details = {
                "status_code": response.status_code,
                "response_text": response.text,
                "headers": dict(response.headers)
            }
            
            try:
                error_data = response.json()
                error_message = error_data.get('message', error_message)
                error_details["response_json"] = error_data
                
                # Log detailed error for debugging
                frappe.log_error(
                    message=(
                        f"Payment API Error: Status {response.status_code}\n"
                        f"Error message: {error_message}\n"
                        f"Full response: {response.text}\n"
                        f"Request headers: {response.request.headers}\n"
                        f"Request body: {response.request.body}"
                    ),
                    title="Payment API Error",
                )

            except json.JSONDecodeError:
                frappe.log_error(
                    message=(
                        f"Payment failed with status {response.status_code}\n"
                        f"Response: {response.text}\n"
                        f"Request headers: {response.request.headers}\n"
                        f"Request body: {response.request.body}"
                    ),
                    title="Payment API Error",
                )
            
            return {
                "success": False,
                "error": error_message,
                "status_code": response.status_code,
                "details": error_details
            }
    
    
    
    # ========== Utility Methods ==========
    
    @frappe.whitelist(allow_guest=True, xss_safe=True)
    def check_wallet_balance(self, wallet_name=None):
        """
        Check balance for a specific virtual wallet
        
        Args:
            wallet_name: Name of the virtual wallet to check
            
        Returns:
            dict: Current balance information for the wallet
        """
        try:
            # If no wallet specified, get first available wallet
            if not wallet_name:
                wallet_list = frappe.get_list("Virtual Wallet", limit=1)
                if not wallet_list:
                    return {
                        "success": False,
                        "error": "No virtual wallets found"
                    }
                wallet_name = wallet_list[0].name
            
            # Get the virtual wallet document
            wallet_doc = frappe.get_doc("Virtual Wallet", wallet_name)

            # Pull live balance from BuyPower API and persist it so inflows
            # are visible even when webhooks haven't fired yet.
            try:
                result = wallet_doc.fetch_remote_balance(update=True)
                if not result.get("success"):
                    frappe.logger().warning(
                        f"Remote balance fetch failed for {wallet_name}: {result.get('error')}"
                    )
            except Exception as fetch_err:
                frappe.logger().warning(
                    f"Could not fetch remote balance for {wallet_name}: {str(fetch_err)}"
                )

            wallet_doc.reload()
            current_balance = flt(wallet_doc.balance or 0.0, 2)

            return {
                "success": True,
                "current_balance": current_balance,
                "formatted_balance": fmt_money(current_balance, currency='NGN'),
                "message": f"Balance for {wallet_name}: {fmt_money(current_balance, currency='NGN')}",
                "wallet_name": wallet_name
            }
            
        except frappe.DoesNotExistError:
            return {
                "success": False,
                "error": f"Virtual wallet '{wallet_name}' not found"
            }
        except Exception as e:
            frappe.log_error(message=f"Error checking wallet balance: {str(e)}", title="Balance Check Error")
            return {
                "success": False,
                "error": f"Error checking wallet balance: {str(e)}"
            }    
    def verify_transaction_pin(self, wallet_name, transaction_pin):
        """
        Verify the transaction PIN for the specified virtual wallet
        
        Args:
            wallet_name: Name of the virtual wallet
            transaction_pin: PIN entered by the user
            
        Returns:
            dict: Verification result
        """
        try:
            # First check if the wallet exists and user has access
            try:
                wallet_doc = frappe.get_doc("Virtual Wallet", wallet_name)
                
                # Check role-based access
                if wallet_doc.role:
                    user_roles = frappe.get_roles(frappe.session.user)
                    if wallet_doc.role not in user_roles:
                        return {
                            "success": False,
                            "error": f"You don't have permission to access this wallet. Required role: {wallet_doc.role}"
                        }
            except frappe.DoesNotExistError:
                return {
                    "success": False,
                    "error": f"Virtual wallet '{wallet_name}' not found"
                }
            
            # Get the Payment Pin record for this wallet
            pin_records = frappe.get_list(
                "Payment Pin",
                filters={"wallet": wallet_name},
                fields=["name"],
                limit=1
            )
            
            if not pin_records:
                return {
                    "success": False,
                    "error": "No PIN found for this wallet. Please set up a PIN first."
                }
            
            # Get the Payment Pin document
            pin_doc = frappe.get_doc("Payment Pin", pin_records[0].name)
            
            # Check if PIN exists in plain text (not encrypted yet)
            if pin_doc.pin:
                # Compare with plain text PIN
                if str(transaction_pin).strip() == str(pin_doc.pin).strip():
                    return {
                        "success": True,
                        "message": "PIN verified successfully"
                    }
                else:
                    return {
                        "success": False,
                        "error": "Incorrect PIN. Please try again."
                    }
            
            # Try to get the decrypted PIN if encrypted
            try:
                stored_pin = pin_doc.get_decrypted_pin()
                if stored_pin:
                    # Verify the PIN
                    if str(transaction_pin).strip() == str(stored_pin).strip():
                        return {
                            "success": True,
                            "message": "PIN verified successfully"
                        }
                    else:
                        return {
                            "success": False,
                            "error": "Incorrect PIN. Please try again."
                        }
                else:
                    return {
                        "success": False,
                        "error": "PIN not properly configured. Please reset your PIN."
                    }
            except Exception as e:
                frappe.log_error(message=f"PIN decryption error: {str(e)}", title="PIN Decryption Error")
                return {
                    "success": False,
                    "error": "Unable to verify PIN. Please contact administrator or reset your PIN."
                }
                
        except Exception as e:
            frappe.log_error(message=f"PIN verification error: {str(e)}", title="PIN Verification Error")
            return {
                "success": False,
                "error": f"PIN verification failed: {str(e)}"
            }
    
    @frappe.whitelist(allow_guest=True, xss_safe=True)
    def check_transaction_status_api(self, transaction_reference):
        """
        Check transaction status using BuyPower MFB API

        Args:
            transaction_reference: Transaction reference to check

        Returns:
            dict: Transaction status information
        """
        try:
            if not transaction_reference:
                return {
                    "success": False,
                    "error": "Transaction reference is required"
                }

            # Get bearer token
            bearer_token = self._get_bearer_token()
            if not bearer_token:
                return {
                    "success": False,
                    "error": "Bearer token not found"
                }

            # BuyPower MFB: GET /v2/transactions/{reference}
            url = f"{self._get_base_url()}/v2/transactions/{transaction_reference}"

            headers = {
                "Authorization": f"Bearer {bearer_token}",
                "Content-Type": "application/json",
            }

            frappe.logger().info(f"Checking transaction status for: {transaction_reference}")

            try:
                response = requests.get(url, headers=headers)
                
                frappe.logger().info(f"Status check response: {response.status_code}")
                frappe.logger().info(f"Status check content: {response.text}")
                
                if response.status_code == 200:
                    response_data = response.json()
                    data = response_data.get('data', response_data)
                    
                    # Update Transaction History status if found
                    try:
                        from purpledove_payment.purpledove_payment.doctype.transaction_history.transaction_history import TransactionHistory
                        
                        # Map API status to our status options
                        status_mapping = {
                            'PAID': 'Successful',
                            'SUCCESSFUL': 'Successful',
                            'SUCCESS': 'Successful',
                            'PENDING': 'Pending',
                            'PROCESSING': 'Processing',
                            'FAILED': 'Failed',
                            'CANCELLED': 'Cancelled'
                        }
                        
                        api_status = (data.get('status') or data.get('transactionStatus') or '').upper()
                        mapped_status = status_mapping.get(api_status, 'Pending')
                        
                        TransactionHistory.update_status(
                            transaction_reference, 
                            mapped_status, 
                            data
                        )
                    except Exception as e:
                        frappe.log_error(message=f"Error updating transaction status: {str(e)}", title="Status Update Error")
                    
                    return {
                        "success": True,
                        "data": data,
                        "message": "Transaction status retrieved successfully"
                    }
                elif response.status_code == 404:
                    return {
                        "success": False,
                        "error": "Transaction not found"
                    }
                else:
                    return {
                        "success": False,
                        "error": f"Status check failed with code {response.status_code}"
                    }
                    
            except requests.RequestException as e:
                frappe.log_error(message=f"Status check request error: {str(e)}", title="Transaction Status Error")
                return {
                    "success": False,
                    "error": "Network error occurred while checking status"
                }
                
        except Exception as e:
            frappe.log_error(message=f"Transaction status check error: {str(e)}", title="Status Check Error")
            return {
                "success": False,
                "error": f"Status check error: {str(e)}"
            }
