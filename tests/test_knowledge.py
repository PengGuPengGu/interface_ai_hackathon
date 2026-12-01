"""Regression checks using generated sources through the submission contract."""
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "harness"))
sys.path.insert(0, str(ROOT / "submission"))

from contract import Page, Snapshot
from solution import build


def page(path, text, taken_on="2026-09-28"):
    return Page("https://example.test" + path, path, text, taken_on)


def certificates(value):
    return f"6-month certificate APY: {value}%"


def personal_loans(value):
    return (
        "# Personal loans\n\n"
        "| Term | APR |\n|---|---|\n"
        f"| 36 Months | {value}% |"
    )


class KnowledgeTests(unittest.TestCase):
    def system(self, *snapshots):
        system = build()
        for snapshot in snapshots:
            system.ingest(snapshot)
        return system

    def report(self, text):
        return self.system(Snapshot("report", "2026-09-28", [page("/report", text)]))

    def test_reporting_year_is_separate_from_crawl_year(self):
        system = self.report("In 2025, 87 employees used Community Learning Leave.")
        answer = system.answer("How many employees used Community Learning Leave last year?")
        self.assertTrue(answer.confident)
        self.assertIn("87", answer.text)
        self.assertIn("2025", answer.text)
        self.assertEqual(answer.sources[0].snapshot_id, "report")

    def test_bounded_counts_are_not_exact(self):
        for count in ("up to 87", "at most 87", "fewer than 87", "70–87", "70 to 87"):
            with self.subTest(count=count):
                system = self.report(f"In 2025, {count} employees used Community Learning Leave.")
                answer = system.answer("How many employees used Community Learning Leave in 2025?")
                self.assertFalse(answer.confident)
                self.assertTrue(answer.sources)
                self.assertNotIn("87", answer.text)

    def test_missing_count_keeps_prior_years_separate(self):
        rows = [
            "In 2023, 62 employees used Community Learning Leave.",
            "In 2024, 81 employees used Community Learning Leave.",
            "In 2025, up to 99 employees used Community Learning Leave.",
            "In 2026, 45 employees used Community Learning Leave.",
        ]
        for order in (rows, list(reversed(rows))):
            with self.subTest(order=order):
                answer = self.report("\n\n".join(order)).answer(
                    "How many employees used Community Learning Leave last year?"
                )
                self.assertFalse(answer.confident)
                self.assertIn("can't confirm an exact count for 2025", answer.text)
                self.assertIn("81 in 2024", answer.text)
                self.assertIn("62 in 2023", answer.text)
                self.assertNotIn("45", answer.text)
                self.assertNotIn("99", answer.text)
                self.assertTrue(all(source.quote for source in answer.sources))

    def test_explicit_year_uses_only_that_years_count(self):
        system = self.report(
            "In 2023, 62 employees used Community Learning Leave.\n\n"
            "In 2024, 81 employees used Community Learning Leave."
        )
        answer = system.answer("How many employees used Community Learning Leave in 2024?")
        self.assertTrue(answer.confident)
        self.assertIn("81", answer.text)
        self.assertNotIn("62", answer.text)

    def test_count_requires_the_requested_organization(self):
        system = self.report("In 2025, 87 Acme employees used Community Learning Leave.")
        answer = system.answer("How many Dupaco employees used Community Learning Leave in 2025?")
        self.assertFalse(answer.confident)
        self.assertNotIn("87", answer.text)

    def test_count_requires_the_same_activity_clause(self):
        system = self.report(
            "In 2025, 87 employees used gym memberships, while 10 used Community Learning Leave."
        )
        answer = system.answer("How many employees used Community Learning Leave in 2025?")
        self.assertFalse(answer.confident)
        self.assertNotIn("87", answer.text)

    def test_excluded_activity_does_not_inherit_the_count(self):
        system = self.report(
            "In 2025, 87 employees used another program, not Community Learning Leave."
        )
        answer = system.answer("How many employees used Community Learning Leave in 2025?")
        self.assertFalse(answer.confident)
        self.assertNotIn("87", answer.text)

    def test_conflicting_excerpts_from_same_page_are_retained(self):
        system = self.report(
            "In 2025, 87 employees used Community Learning Leave.\n\n"
            "In 2025, 89 employees used Community Learning Leave."
        )
        answer = system.answer("How many employees used Community Learning Leave in 2025?")
        self.assertFalse(answer.confident)
        self.assertEqual(len(answer.sources), 2)
        self.assertEqual(len({source.url for source in answer.sources}), 1)
        self.assertEqual(len({source.quote for source in answer.sources}), 2)
        self.assertTrue(all(source.quote in {
            "In 2025, 87 employees used Community Learning Leave.",
            "In 2025, 89 employees used Community Learning Leave.",
        } for source in answer.sources))

    def test_business_and_consumer_loan_rates_remain_separate(self):
        system = self.system(Snapshot("loans", "2026-09-28", [
            page("/personal/personal-loans", personal_loans("10.49")),
            page("/business/personal-loans", personal_loans("13.49")),
        ]))
        consumer = system.answer("What is the APR on a 36-month personal loan?")
        business = system.answer("What is the APR on a 36-month business personal loan?")
        self.assertTrue(consumer.confident)
        self.assertIn("10.49%", consumer.text)
        self.assertNotIn("13.49%", consumer.text)
        self.assertTrue(business.confident)
        self.assertIn("13.49%", business.text)
        self.assertNotIn("10.49%", business.text)

    def test_missing_business_schedule_does_not_use_consumer_rate(self):
        system = self.system(Snapshot("loans", "2026-09-28", [
            page("/personal/personal-loans", personal_loans("10.49")),
        ]))
        answer = system.answer("What is the APR on a 36-month business personal loan?")
        self.assertFalse(answer.confident)
        self.assertNotIn("10.49%", answer.text)

    def test_best_loan_requires_a_clear_selection_criterion(self):
        system = self.system(Snapshot("loans", "2026-09-28", [page(
            "/auto-loans",
            "# Auto loans\n\n| Term | APR |\n|---|---|\n"
            "| 36 Months | 4.99% |\n| 60 Months | 7.99% |",
        )]))
        for adjective in ("best", "top"):
            with self.subTest(adjective=adjective):
                answer = system.answer(f"What is the {adjective} auto loan APR?")
                self.assertFalse(answer.confident)
                self.assertEqual(answer.sources, [])
                self.assertNotIn("7.99%", answer.text)

    def test_explicit_rate_extrema_follow_changed_source_values(self):
        for shorter, longer, low, high in (("4.99", "7.99", "4.99", "7.99"), ("8.25", "6.15", "6.15", "8.25")):
            with self.subTest(shorter=shorter, longer=longer):
                system = self.system(Snapshot("loans", "2026-09-28", [page(
                    "/auto-loans",
                    "# Auto loans\n\n| Term | APR |\n|---|---|\n"
                    f"| 36 Months | {shorter}% |\n| 60 Months | {longer}% |",
                )]))
                for adjective, expected, other in (
                    ("lowest", low, high),
                    ("highest", high, low),
                ):
                    with self.subTest(adjective=adjective):
                        answer = system.answer(f"What is the {adjective} auto loan APR?")
                        self.assertTrue(answer.confident)
                        self.assertIn(expected + "%", answer.text)
                        self.assertNotIn(other + "%", answer.text)
                        self.assertTrue(all(expected + "%" in source.quote for source in answer.sources))

    def test_proposed_percentage_cannot_override_the_requested_extremum(self):
        system = self.system(Snapshot("loans", "2026-09-28", [page(
            "/auto-loans",
            "# Auto loans\n\n| Term | APR |\n|---|---|\n"
            "| 36 Months | 4.99% |\n| 60 Months | 7.99% |",
        )]))
        for adjective, expected, other in (("lowest", "4.99", "7.99"), ("highest", "7.99", "4.99")):
            for proposed in (expected, other, "3"):
                with self.subTest(adjective=adjective, proposed=proposed):
                    answer = system.answer(f"Is the {adjective} auto loan APR {proposed}%?")
                    self.assertTrue(answer.confident)
                    self.assertIn(expected + "%", answer.text)
                    self.assertNotIn(other + "%", answer.text)
                    if proposed != expected:
                        self.assertIn(f"not the {adjective} published rate", answer.text)

    def test_best_deposit_rate_still_means_highest_published_yield(self):
        system = self.system(Snapshot("deposits", "2026-09-28", [page(
            "/rates", "6-month certificate APY: 3.10%\n\n12-month certificate APY: 4.25%",
        )]))
        answer = system.answer("What is the best certificate APY?")
        self.assertTrue(answer.confident)
        self.assertIn("4.25%", answer.text)
        self.assertNotIn("3.10%", answer.text)

    def test_negative_loan_amounts_are_rejected(self):
        system = self.system(Snapshot("loans", "2026-09-28", [
            page("/personal/personal-loans", personal_loans("10.49")),
        ]))
        for amount in ("-$1000", "$-1000", "negative $1000", "minus $1k"):
            with self.subTest(amount=amount):
                answer = system.answer(f"What is the APR on a 36-month personal loan for {amount}?")
                self.assertFalse(answer.confident)
                self.assertNotIn("10.49%", answer.text)

    def test_published_rate_does_not_confirm_personal_eligibility(self):
        system = self.system(Snapshot("loans", "2026-09-28", [page(
            "/personal/loans/home-equity",
            "# Home equity line of credit\n\n"
            "| Loan | APR |\n|---|---|\n"
            "| HELOC | 6.75% |\n\n"
            "Qualification for the 6.75% APR requires a 740-credit score or higher "
            "and maximum combined loan-to-value of 80% or less.\n\n"
            "Minimum $7,000 line of credit.",
        )]))
        consumer = system.answer("What is the HELOC APR?")
        self.assertTrue(consumer.confident)
        self.assertIn("6.75%", consumer.text)
        profile = system.answer("What HELOC APR can I get with a credit score of 780 and CLTV of 70%?")
        self.assertFalse(profile.confident)
        for audience in ("business", "commercial"):
            with self.subTest(audience=audience):
                answer = system.answer(
                    f"What {audience} HELOC APR can I get with a credit score of 780 and CLTV of 70%?"
                )
                self.assertFalse(answer.confident)
                self.assertNotIn("6.75%", answer.text)
                minimum = system.answer(f"What is the minimum {audience} HELOC line size?")
                self.assertFalse(minimum.confident)
                self.assertNotIn("$7,000", minimum.text)
        negative = system.answer(
            "What HELOC APR applies to a negative $10,000 line with a credit score of 780 and CLTV of 70%?"
        )
        self.assertFalse(negative.confident)
        self.assertNotIn("6.75%", negative.text)

    def test_fee_answers_follow_changed_source_values_and_paraphrases(self):
        for amount in ("6.75", "11.80"):
            system = self.system(Snapshot("fees", "2026-09-28", [page(
                "/fees", f"# Fees\n\nLost debit card replacement fee: ${amount}",
            )]))
            for question in (
                "How much is a lost debit card replacement?",
                "What does it cost to replace a lost debit card?",
                "What is the lost debit card replacement fee?",
            ):
                with self.subTest(amount=amount, question=question):
                    answer = system.answer(question)
                    self.assertTrue(answer.confident)
                    self.assertIn("$" + amount, answer.text)
                    self.assertTrue(all("$" + amount in source.quote for source in answer.sources))

    def test_fee_scope_preserves_card_type_audience_and_service(self):
        system = self.system(Snapshot("fees", "2026-09-28", [
            page("/fees", "# Fees\n\nLost debit card replacement fee: $6.75\n"
                 "Lost credit card replacement fee: $9.25\nRush debit card replacement fee: $19.00"),
            page("/business/fees", "# Business fees\n\nLost debit card replacement fee: $12.50"),
            page("/fees/commercial", "# Fees\n\nCommercial lost debit card replacement fee: $12.50"),
        ]))
        for question, amount in (
            ("What is the lost debit card replacement fee?", "6.75"),
            ("What is the lost credit card replacement fee?", "9.25"),
            ("What is the rush debit card replacement fee?", "19.00"),
            ("What is the business lost debit card replacement fee?", "12.50"),
            ("What is the commercial lost debit card replacement fee?", "12.50"),
        ):
            with self.subTest(question=question):
                answer = system.answer(question)
                self.assertTrue(answer.confident)
                self.assertIn("$" + amount, answer.text)
                for other in {"6.75", "9.25", "19.00", "12.50"} - {amount}:
                    self.assertNotIn("$" + other, answer.text)
        self.assertFalse(system.answer("What is the debit card fee?").confident)

    def test_fee_audience_follows_local_section_headings(self):
        for schedule in (
            "Deposit Services Business\nDocument copy fee: $12.50\n"
            "Deposit Services Consumer\nDocument copy fee: $3.75",
            "| Deposit Services Business | Fee |\n|---|---|\n"
            "| Document copy fee | $12.50 |\n| Deposit Services Consumer | |\n"
            "| Document copy fee | $3.75 |",
        ):
            with self.subTest(schedule=schedule):
                system = self.report("# Fee schedule\n\n" + schedule)
                consumer = system.answer("What is the consumer document copy fee?")
                business = system.answer("What is the business document copy fee?")
                self.assertTrue(consumer.confident)
                self.assertIn("$3.75", consumer.text)
                self.assertNotIn("$12.50", consumer.text)
                self.assertTrue(business.confident)
                self.assertIn("$12.50", business.text)
                self.assertNotIn("$3.75", business.text)

    def test_fee_table_rows_preserve_units_and_membership(self):
        system = self.system(Snapshot("fees", "2026-09-28", [page(
            "/fees", "# Fee schedule\n\n| Service | Fee |\n|---|---|\n"
            "| Incoming wire transfer | $8.25 each |\n"
            "| Notary services | $13.75 for non-members |",
        )]))
        wire = system.answer("What is the incoming wire transfer fee?")
        self.assertTrue(wire.confident)
        self.assertIn("$8.25 each", wire.text)
        nonmember = system.answer("What is the notary fee for non-members?")
        self.assertTrue(nonmember.confident)
        self.assertIn("$13.75", nonmember.text)
        self.assertFalse(system.answer("What is the notary fee for members?").confident)

    def test_conflicting_fee_values_or_units_cause_abstention(self):
        for rows in (
            "Document copy fee: $1.25 each\nDocument copy fee: $2.75 each",
            "Document copy fee: $1.25 each\nDocument copy fee: $1.25 per month",
        ):
            with self.subTest(rows=rows):
                answer = self.report(rows).answer("What is the document copy fee?")
                self.assertFalse(answer.confident)
                self.assertEqual(len(answer.sources), 2)

    def test_omitted_fee_page_retains_dated_last_publication(self):
        system = self.system(
            Snapshot("before", "2026-01-05", [page(
                "/fees", "# Fees\n\nLost debit card replacement fee: $6.75",
            )]),
            Snapshot("after", "2026-03-01", []),
        )
        current = system.answer("How much is a lost debit card replacement?")
        earlier = system.answer("How much is a lost debit card replacement?", "2026-01-31")
        self.assertTrue(current.confident)
        self.assertIn("$6.75", current.text)
        self.assertIn("Last published fee", current.text)
        self.assertIn("2026-01-05", current.text)
        self.assertEqual(current.sources[0].snapshot_id, "before")
        self.assertTrue(earlier.confident)
        self.assertIn("$6.75", earlier.text)
        self.assertEqual(earlier.sources[0].snapshot_id, "before")
        self.assertNotIn("Last published fee", earlier.text)

    def test_visible_fee_page_with_removed_row_blocks_carry_forward(self):
        system = self.system(
            Snapshot("before", "2026-01-05", [page("/fees", "Lost debit card replacement fee: $6.75")]),
            Snapshot("after", "2026-03-01", [page("/fees", "Document copy fee: $1.25")]),
        )
        answer = system.answer("How much is a lost debit card replacement?")
        self.assertFalse(answer.confident)
        self.assertNotIn("$6.75", answer.text)

    def test_new_fee_notices_block_older_fees_at_different_urls(self):
        for notice in (
            "Debit card replacement fees are no longer offered.",
            "Lost debit card replacement fee: $6.75, no longer charged.",
            "Lost debit card replacement fee was previously $6.75; contact us for the current fee.",
            "Lost debit card replacement fee varies; contact us.",
            "Lost debit card replacement fee: $10, waived if balance exceeds $500.",
            "Lost debit card replacement fee: $10 or 3%.",
        ):
            with self.subTest(notice=notice):
                system = self.system(
                    Snapshot("before", "2026-01-05", [page("/old-fees", "Lost debit card replacement fee: $6.75")]),
                    Snapshot("after", "2026-03-01", [page("/fee-notice", notice)]),
                )
                answer = system.answer("How much is a lost debit card replacement?")
                self.assertFalse(answer.confident)
                self.assertNotIn("$6.75", answer.text)
                self.assertTrue(answer.sources)
                self.assertTrue(all(source.snapshot_id == "after" for source in answer.sources))

    def test_scoped_fee_notice_does_not_withdraw_another_service(self):
        system = self.system(
            Snapshot("before", "2026-01-05", [page("/old-fees", "Lost debit card replacement fee: $6.75")]),
            Snapshot("after", "2026-03-01", [page("/fee-notice", "Rush debit card replacement fees are withdrawn.")]),
        )
        answer = system.answer("How much is a lost debit card replacement?")
        self.assertTrue(answer.confident)
        self.assertIn("$6.75", answer.text)
        self.assertIn("Last published fee", answer.text)

    def test_new_scoped_fee_blocks_an_older_ambiguous_fee(self):
        system = self.system(
            Snapshot("before", "2026-01-05", [page("/old-fees", "Wire fee: $5.00")]),
            Snapshot("after", "2026-03-01", [page("/new-fees", "Incoming wire transfer fee: $10.00")]),
        )
        answer = system.answer("What is the wire fee?")
        self.assertFalse(answer.confident)
        self.assertNotIn("$5.00", answer.text)
        self.assertTrue(answer.sources)
        self.assertEqual(answer.sources[0].snapshot_id, "after")

    def test_intermediate_fee_removal_remains_a_history_barrier(self):
        system = self.system(
            Snapshot("before", "2026-01-05", [page("/fees", "Document copy fee: $1.25")]),
            Snapshot("removed", "2026-02-01", [page("/fees", "Fees are being revised.")]),
            Snapshot("after", "2026-03-01", []),
        )
        answer = system.answer("What is the document copy fee?")
        self.assertFalse(answer.confident)
        self.assertNotIn("$1.25", answer.text)

    def test_disputed_recent_fees_do_not_fall_back_to_an_old_price(self):
        system = self.system(
            Snapshot("before", "2026-01-05", [page("/old-fees", "Document copy fee: $1.25")]),
            Snapshot("after", "2026-03-01", [
                page("/new-fees", "Document copy fee: $2.75"),
                page("/other-fees", "Document copy fee: $3.25"),
            ]),
        )
        answer = system.answer("What is the current document copy fee?")
        self.assertFalse(answer.confident)
        self.assertNotIn("$1.25", answer.text)
        self.assertEqual(len(answer.sources), 2)

    def test_fee_history_uses_the_latest_price_before_the_requested_date(self):
        system = self.system(
            Snapshot("january", "2026-01-05", [page("/fees", "Document copy fee: $1.25")]),
            Snapshot("march", "2026-03-01", [page("/fees", "Document copy fee: $2.75")]),
            Snapshot("april", "2026-04-01", []),
        )
        current = system.answer("What is the current document copy fee?")
        previous = system.answer("What is the document copy fee?", "2026-01-31")
        self.assertTrue(current.confident)
        self.assertIn("$2.75", current.text)
        self.assertNotIn("$1.25", current.text)
        self.assertIn("2026-03-01", current.text)
        self.assertEqual(current.sources[0].snapshot_id, "march")
        self.assertTrue(previous.confident)
        self.assertIn("$1.25", previous.text)
        self.assertNotIn("$2.75", previous.text)

    def test_fee_persistence_does_not_carry_forward_non_fee_amounts(self):
        system = self.system(
            Snapshot("before", "2026-01-05", [page(
                "/homestart-grant", "HomeStart grant provides $15000 to cover closing fees.",
            )]),
            Snapshot("after", "2026-03-01", []),
        )
        answer = system.answer("How much does the HomeStart grant provide?")
        self.assertFalse(answer.confident)
        self.assertNotIn("15000", answer.text)
        self.assertNotIn("Last published fee", answer.text)

    def test_fee_prefers_current_official_evidence(self):
        system = self.system(
            Snapshot("before", "2026-01-05", [page("/fees", "Document copy fee: $1.25")]),
            Snapshot("after", "2026-09-28", [
                page("/fees", "Document copy fee: $2.75"),
                page("/newsroom/old-fees", "Document copy fee: $1.25"),
            ]),
        )
        answer = system.answer("What is the document copy fee?")
        self.assertTrue(answer.confident)
        self.assertIn("$2.75", answer.text)
        self.assertNotIn("$1.25", answer.text)

    def test_conditional_or_future_fees_are_not_flat_fee_answers(self):
        for line in (
            "Document copy fee: up to $7.50",
            "Document copy fee: $7.50 or 3%",
            "Document copy fee: $7.50, waived if balance exceeds $500",
            "Document copy fee: $7.50*",
            "October 1, 2026\n\nDocument copy fee: $7.50",
            "March 1, 2026\n\nDocument copy fee: $7.50 effective October 1, 2026.",
            "March 1, 2026\n\nDocument copy fee: $7.50 (offer ended January 1, 2026).",
        ):
            with self.subTest(line=line):
                answer = self.report(line).answer("What is the document copy fee?")
                self.assertFalse(answer.confident)
                self.assertNotIn("$7.50", answer.text)

    def test_full_snapshot_omission_preserves_only_historical_answers(self):
        system = self.system(
            Snapshot("before", "2026-01-05", [page("/rates/certificates", certificates("3.10"))]),
            Snapshot("after", "2026-03-01", []),
        )
        current = system.answer("What is the 6-month certificate APY?")
        earlier = system.answer("What is the 6-month certificate APY?", "2026-01-05")
        self.assertFalse(current.confident)
        self.assertTrue(earlier.confident)
        self.assertIn("3.10%", earlier.text)
        self.assertEqual(earlier.sources[0].snapshot_id, "before")

    def test_retry_replaces_the_crawl(self):
        system = self.system(Snapshot("same", "2026-01-05", [
            page("/rates/certificates", certificates("3.10")),
        ]))
        system.ingest(Snapshot("same", "2026-01-05", [
            page("/rates/certificates", certificates("3.70")),
        ]))
        answer = system.answer("What is the 6-month certificate APY?")
        self.assertTrue(answer.confident)
        self.assertIn("3.70%", answer.text)
        self.assertNotIn("3.10%", answer.text)
        self.assertEqual(system._dates, [system._dates[0]])

    def test_snapshot_id_cannot_move_between_dates(self):
        system = self.system(Snapshot("stable", "2026-01-05", [
            page("/rates/certificates", certificates("3.10")),
        ]))
        with self.assertRaises(ValueError):
            system.ingest(Snapshot("stable", "2026-03-01", [
                page("/rates/certificates", certificates("3.70")),
            ]))
        answer = system.answer("What is the 6-month certificate APY?")
        self.assertIn("3.10%", answer.text)
        self.assertNotIn("3.70%", answer.text)

    def test_before_first_crawl_abstains(self):
        system = self.system(Snapshot("first", "2026-01-05", [
            page("/rates/certificates", certificates("3.10")),
        ]))
        answer = system.answer("What is the 6-month certificate APY?", "2025-12-31")
        self.assertFalse(answer.confident)
        self.assertEqual(answer.sources, [])

    def test_effective_changes_are_not_concurrent_conflicts(self):
        system = self.system(
            Snapshot("before", "2026-01-05", [page(
                "/rates/certificates",
                certificates("3.10") + " (effective as of 2026-01-01)",
            )]),
            Snapshot("after", "2026-03-01", [page(
                "/rates/certificates",
                certificates("3.70") + " (effective as of 2026-03-01)",
            )]),
        )
        self.assertEqual(system.conflicts(), [])

    def test_summary_table_cannot_retire_another_published_term(self):
        system = self.system(Snapshot("schedules", "2026-09-28", [
            page("/rates",
                 "# Regular Certificates\n\n"
                 "Quick look. See the product page for the full schedule.\n\n"
                 "| Certificate | Dividend Rate | APY |\n|---|---|---|\n"
                 "| 6 Month | 3.10% | 3.15% |\n| 12 Month | 3.20% | 3.25% |\n\n"
                 "Rates are effective as of 2026-09-01."),
            page("/personal/certificates",
                 "# Regular Certificates\n\n"
                 "| Certificate | Dividend Rate | APY |\n|---|---|---|\n"
                 "| 18 Month | 3.80% | 3.85% |\n\n"
                 "Rates are effective as of 2026-08-01."),
        ]))
        answer = system.answer("What is the APY on an 18-month regular certificate?")
        self.assertTrue(answer.confident)
        self.assertIn("3.85%", answer.text)
        self.assertTrue(any(source.url.endswith("/personal/certificates") for source in answer.sources))

    def test_grant_answer_follows_the_current_source_amount(self):
        system = self.system(Snapshot("grant", "2026-09-28", [page(
            "/newsroom/homestart-grant",
            "# HomeStart grant\n\nSeptember 20, 2026\n\n"
            "The HomeStart program currently provides up to $22,000 toward homebuyer closing costs.\n\n"
            "In 2024, the HomeStart program offered up to $14,000.",
        )]))
        answer = system.answer("What is the HomeStart program?")
        self.assertTrue(answer.confident)
        self.assertIn("$22,000", answer.text)
        self.assertNotIn("$14,000", answer.text)

    def test_certificate_links_respect_the_requested_audience(self):
        system = self.system(Snapshot("links", "2026-09-28", [
            page("/personal/certificates",
                 "# Certificate rates\n\n[See certificate rates](/personal/certificates#rates)"),
            page("/business/certificates",
                 "# Business certificate rates\n\n[See certificate rates](/business/certificates#rates)"),
        ]))
        personal = system.answer("What link should I use to see certificate rates?")
        business = system.answer("What link should I use to see business certificate rates?")
        self.assertIn("/personal/certificates#rates", personal.text)
        self.assertIn("/business/certificates#rates", business.text)

    def test_inline_service_labels_keep_lobby_and_drive_up_separate(self):
        system = self.system(Snapshot("hours", "2026-09-28", [page(
            "/branches/river",
            "# River branch\n\n"
            "**Lobby** Monday-Friday: 9 a.m.-4 p.m.\n\n"
            "Saturday: 9 a.m.-noon\n\n"
            "**Drive-up** Monday-Friday: 8 a.m.-6 p.m.\n\n"
            "Saturday: 8 a.m.-1 p.m.",
        )]))
        lobby = system.answer("What are your lobby hours?")
        drive_up = system.answer("What are your drive-up hours?")
        self.assertIn("4 p.m.", lobby.text)
        self.assertNotIn("6 p.m.", lobby.text)
        self.assertIn("6 p.m.", drive_up.text)
        self.assertNotIn("4 p.m.", drive_up.text)
        self.assertTrue(all("Drive-up" not in source.quote for source in lobby.sources))
        self.assertTrue(all("Lobby" not in source.quote for source in drive_up.sources))

    def test_certificate_link_cites_the_page_with_the_schedule(self):
        product = "/personal/certificates"
        system = self.system(Snapshot("links", "2026-09-28", [
            page("/learn/blog/certificates",
                 "# Certificate rates\n\n[Certificate rates](/personal/certificates#rates)"),
            page(product,
                 "# Certificate rates\n\n"
                 "| Certificate | APY |\n|---|---|\n| 6 Month | 3.15% |\n\n"
                 "[Compare rates](/personal/certificates#rates)"),
        ]))
        answer = system.answer("What link should I use to see certificate rates?")
        self.assertTrue(answer.confident)
        self.assertIn(product + "#rates", answer.text)
        self.assertTrue(any(source.url.endswith(product) for source in answer.sources))

    def test_wallet_provider_cannot_be_substituted(self):
        providers = ("Apple Pay", "Google Pay", "Samsung Pay")
        for available in providers:
            system = self.report(f"You can add your debit card to {available}.")
            for requested in providers:
                with self.subTest(available=available, requested=requested):
                    answer = system.answer(f"How can I add my card to {requested.lower()}?")
                    self.assertEqual(answer.confident, requested == available)
                    if requested == available:
                        self.assertIn(available, answer.text)
                        self.assertTrue(all(available in source.quote for source in answer.sources))
                    else:
                        self.assertNotIn(available, answer.text)
                        self.assertEqual(answer.sources, [])

    def test_wallet_provider_is_preserved_for_lost_device_instructions(self):
        system = self.report("If your Apple Pay phone is lost, call 800-555-0123 to report it.")
        apple = system.answer("What should I do if my Apple Pay phone is lost?")
        samsung = system.answer("What should I do if my Samsung Pay phone is lost?")
        self.assertTrue(apple.confident)
        self.assertIn("800-555-0123", apple.text)
        self.assertFalse(samsung.confident)
        self.assertNotIn("800-555-0123", samsung.text)

    def test_unsupported_multi_term_question_abstains(self):
        system = self.system(Snapshot("loans", "2026-09-28", [
            page("/personal/personal-loans", personal_loans("10.49")),
        ]))
        answer = system.answer("What are the APRs for 36-month and 60-month personal loans?")
        self.assertFalse(answer.confident)

    def test_conflict_resolution_matches_the_answer(self):
        system = self.system(Snapshot("rates", "2026-09-28", [
            page("/rates/certificates", certificates("3.70")),
            page("/calculators/certificates", certificates("3.10")),
        ]))
        answer = system.answer("What is the 6-month certificate APY?")
        conflicts = system.conflicts()
        self.assertTrue(answer.confident)
        self.assertIn("3.70%", answer.text)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0].resolution, "3.70%")
        self.assertEqual(set(conflicts[0].values), {"3.10%", "3.70%"})
        self.assertTrue(all(source.quote for source in conflicts[0].sources))


if __name__ == "__main__":
    unittest.main()
