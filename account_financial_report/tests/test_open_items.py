# Author: Julien Coux
# Copyright 2016 Camptocamp SA
# Copyright 2024 Tecnativa - Carolina Fernandez
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

from datetime import timedelta

from odoo import Command
from odoo.fields import Date
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestOpenItems(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(
            context=dict(
                cls.env.context,
                mail_create_nolog=True,
                mail_create_nosubscribe=True,
                mail_notrack=True,
                no_reset_password=True,
                tracking_disable=True,
            )
        )
        cls.account001 = cls.env["account.account"].create(
            {
                "code": "001",
                "name": "Account 001",
                "account_type": "income_other",
                "reconcile": True,
            }
        )

    def test_partner_filter(self):
        partner_1 = self.env.ref("base.res_partner_1")
        partner_2 = self.env.ref("base.res_partner_2")
        partner_3 = self.env.ref("base.res_partner_3")
        partner_4 = self.env.ref("base.res_partner_4")
        partner_1.write({"is_company": False, "parent_id": partner_2.id})
        partner_3.write({"is_company": False})

        expected_list = [partner_2.id, partner_3.id, partner_4.id]
        context = {
            "active_ids": [partner_1.id, partner_2.id, partner_3.id, partner_4.id],
            "active_model": "res.partner",
        }

        wizard = self.env["open.items.report.wizard"].with_context(**context)
        self.assertEqual(wizard._default_partners(), expected_list)

    def test_open_items_grouped_by(self):
        open_item_wizard = self.env["open.items.report.wizard"]
        all_accounts = self.env["account.account"].search(
            [
                ("reconcile", "=", True),
            ],
            order="code",
        )
        wizard = open_item_wizard.create(
            {
                "date_at": Date.today(),
                "account_code_from": self.account001.id,
                "account_code_to": all_accounts[-1].id,
                "grouped_by": "salesperson",
            }
        )
        wizard.on_change_account_range()
        res = wizard._prepare_report_data()
        self.assertEqual(res["grouped_by"], wizard.grouped_by)

    def test_reconciliation_after_cutoff_keeps_item_open(self):
        today = Date.today()
        settlement_date = today + timedelta(days=2)
        receivable = self.company_data["default_account_receivable"]
        counterpart = self.company_data["default_account_expense"]
        journal = self.company_data["default_journal_misc"]
        moves = self.env["account.move"].create(
            [
                {
                    "date": posting_date,
                    "journal_id": journal.id,
                    "line_ids": [
                        Command.create(
                            {
                                "account_id": receivable.id,
                                "partner_id": self.partner_a.id,
                                "date_maturity": posting_date,
                                "balance": amount,
                            }
                        ),
                        Command.create(
                            {"account_id": counterpart.id, "balance": -amount}
                        ),
                    ],
                }
                for posting_date, amount in (
                    (today - timedelta(days=1), 100),
                    (settlement_date, -100),
                )
            ]
        )
        moves.action_post()
        receivable_lines = moves.line_ids.filtered_domain(
            [("account_id", "=", receivable.id)]
        )
        receivable_lines.reconcile()
        self.assertTrue(all(receivable_lines.mapped("reconciled")))

        for report_name in ("open_items", "aged_partner_balance"):
            for cutoff, expected in (
                (today, 100),
                (today + timedelta(days=1), 100),
                (settlement_date, 0),
            ):
                with self.subTest(report=report_name, cutoff=cutoff):
                    wizard = self.env[
                        report_name.replace("_", ".") + ".report.wizard"
                    ].create(
                        {
                            "date_at": cutoff,
                            "account_ids": [Command.set(receivable.ids)],
                            "partner_ids": [Command.set(self.partner_a.ids)],
                        }
                    )
                    data = wizard._prepare_report_data()
                    data["date_at"] = Date.to_string(cutoff)
                    report = self.env[f"report.account_financial_report.{report_name}"]
                    values = report._get_report_values(wizard.ids, data)
                    if report_name == "open_items":
                        total = values["total_amount"].get(receivable.id, {})
                        residual = total.get("residual", 0)
                    else:
                        residual = sum(
                            row["residual"] for row in values["aged_partner_balance"]
                        )
                    self.assertEqual(residual, expected)
