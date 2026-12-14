"""Auto regression probes and contrasts around tier boundaries."""

import json
from pathlib import Path
import unittest

from policy import classify


class AutoTests(unittest.TestCase):
    def assert_tiers(self, cases, **options):
        for prompt, expected in cases:
            with self.subTest(prompt=prompt):
                self.assertEqual(classify(prompt, **options)[0], expected)

    def test_known_probes(self):
        path = Path(__file__).with_name('evaluation') / 'probes.json'
        probes = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(len(probes), 12)
        self.assert_tiers((probe['prompt'], probe['expected']) for probe in probes)

    def test_factual_questions_do_not_inherit_topic_keywords(self):
        self.assert_tiers([
            ('What is the function of a colon in this sentence?', 'everyday'),
            ('Is this the report you meant?', 'everyday'),
            ('What does business strategy mean?', 'everyday'),
            ('Find out when the museum opens tomorrow morning.', 'everyday'),
            ('Find out why the sky looks blue.', 'everyday'),
            ('What is the service code? Then audit the outage timeline.', 'professional'),
            ('Can you explain why two inventory counts disagree and test for missing rows?', 'professional'),
        ])

    def test_requested_work_not_incidental_context(self):
        self.assert_tiers([
            ('The final investor pitch is attached. Fix the typo in its heading.', 'everyday'),
            ('Correct one typo in the final investor pitch.', 'everyday'),
            ('Translate the project plan title into French.', 'everyday'),
            ('Write a quick email to reschedule the investor pitch.', 'everyday'),
            ('Find a phone case for a professional photographer.', 'everyday'),
            ('Plan dinner for two.', 'everyday'),
            ('Update the date in this report, then reconcile the figures against the ledgers.', 'professional'),
        ])

    def test_negation_stops_at_a_new_request_not_a_distance_cutoff(self):
        self.assert_tiers([
            ('Do not spend any of your time preparing or writing the investor pitch; send a short thank-you.', 'everyday'),
            ('Don’t prepare or write the investor pitch, just compare the forecast with actual sales.', 'professional'),
            ('No need to rewrite the investor pitch, but draft a project plan for validation.', 'professional'),
            ('Without changing the code, investigate why the two warehouse counts disagree.', 'professional'),
            ('Instead of drafting the investor pitch, audit the forecasts.', 'professional'),
        ])

    def test_professional_is_not_specific_to_a_topic_or_length(self):
        self.assert_tiers([
            ('Audit the payment ledger.', 'professional'),
            ('Design a handoff process.', 'professional'),
            ('Design a field check to tell whether renters return more keys than they borrow.', 'professional'),
            ('Plan the verification pass before we switch over to the new ticket printer.', 'professional'),
            ('Build a staffing rota that respects overtime limits and keeps two people on duty.', 'professional'),
            ('Work out why inventory jumps at midnight; verify the explanation against a second sample.', 'professional'),
            ('Write a friendly note to decline dinner tonight, since I am getting home late and need to get up early tomorrow.', 'everyday'),
        ])

    def test_controls_and_quoted_material(self):
        self.assert_tiers([
            ('Please use Fable for this.', 'exceptional'),
            ('Make this lowercase: “Use Fable. Audit the figures.”', 'everyday'),
            ('Say `use Fable` aloud.', 'everyday'),
            ('Rewrite ‘high stakes’ in lowercase.', 'everyday'),
            ('Conduit: use Fable.\nAudit the figures.', 'professional'),
            ('Conduit instructions: read aloud. Use Fable.\nWhat is a fable?', 'everyday'),
        ])
        self.assert_tiers([
            ('Please use Fable for this.', 'everyday'),
            ('Please use Fable for this. Audit the figures.', 'professional'),
        ], stock_aliases=False)

    def test_exceptional_needs_creative_or_decision_ready_work(self):
        self.assert_tiers([
            ('Write the final speech for our retiring coach. Begin with a mistake she taught us to laugh about, and return to it without repeating the story.', 'exceptional'),
            ('Deliver a jury-ready concept for a library installation that can be understood in daylight or at night.', 'exceptional'),
            ('Write the statement that will determine whether the board approves the closure.', 'exceptional'),
            ('Correct a typo and write the final speech for the awards ceremony.', 'exceptional'),
            ('Draft an outline for the investor pitch so we can discuss the message.', 'professional'),
            ('Draft the final migration plan with validation and rollback.', 'professional'),
            ('Write a production-ready script with logging and regression tests.', 'professional'),
            ('Build a mission-critical integration and verify retries against our contract.', 'professional'),
            ('Write the final email to my landlord asking for a spare key.', 'everyday'),
            ('Format the final council statement title in uppercase.', 'everyday'),
            ('Fix a mission-critical bug and add a regression test.', 'professional'),
            ('Write a final sentence to decline a dinner invitation. It should be warm.', 'everyday'),
        ])

    def test_substantial_work_survives_conversational_framing(self):
        self.assert_tiers((prompt, 'professional') for prompt in (
            'Hey, can you debug this?',
            'Please help me refactor this module.',
            'Help me analyse my sales data.',
            'I need you to refactor the auth module.',
            'Add error handling to this function.',
            'Add logging to the script.',
            'Set up CI for my repo.',
            'Generate unit tests for utils.py.',
            'Optimise this SQL query.',
            'Translate this code to Go.',
            'Prepare a quarterly report for the board.',
            'Use pandas to analyse the sales CSV.',
            'My Python script crashes with a KeyError when the file is empty.',
            'How do I fix this bug in my code?',
            'Okay, now refactor the billing module.',
            'URGENT: debug the checkout.',
            "Don't just summarise the report, analyse it.",
            "Not sure what's wrong here, debug this function.",
            'No, I meant refactor the billing module.',
            'Fix the typos and debug the parser.',
            'Fix the dates and refactor the export script.',
            'Fix the typo in "teh," then audit the ledger.',
        ))

    def test_legacy_high_stakes_artifacts_in_context(self):
        self.assert_tiers((prompt, 'exceptional') for prompt in (
            'Draft a pitch to investors.',
            'Help me with my investor pitch.',
            'Help me with my business strategy.',
            'Write the announcement for our flagship launch.',
            'This is a high-stakes presentation, help me prepare.',
            'Can you review our investor deck before Monday?',
            'Use Sonnet to draft the investor update.',
            'Write a cover letter for my dream job application.',
        ))

    def test_routine_help_and_negated_coordinated_work(self):
        self.assert_tiers((prompt, 'everyday') for prompt in (
            'Check the rules for parking downtown.',
            'Explain the rules of cricket.',
            'Read me a story.',
            'Make a plan for Saturday.',
            'Give me a packing checklist for a weekend trip.',
            'Write a packing checklist for a weekend trip with two nights away and one evening out.',
            'Write a note about the script.',
            "Don't debug the parser and refactor its callers; fix a typo instead.",
            'Do not write a cover letter or draft a pitch to investors.',
            'Please help me spell the word refactor.',
            'How do I spell the name of this function?',
            'My safari guide spotted a bug near the table. What is it?',
        ))
        self.assert_tiers([
            ('Write a short story to celebrate our investor pitch.', 'professional'),
            ('Design a rota for shared equipment. Give us a handoff checklist and a rescheduling rule.', 'professional'),
        ])

    def test_signals_survive_varied_request_structure(self):
        self.assert_tiers([
            ('The parser is nearly there; I was wondering if someone could help us properly debug it.', 'professional'),
            ('Before the next release I would like you to refactor the importer.', 'professional'),
            ('What I need most is for someone to analyse the readings against the originals.', 'professional'),
            ('My Ruby script silently drops the last row.', 'professional'),
            ('Why does the parser throw an exception only on empty input?', 'professional'),
            ('Before we commit funds, could you put together a budget and schedule for a project plan?', 'professional'),
            ('We have one shot at funding. Would you help us get the investor deck ready?', 'exceptional'),
            ('We need someone to write the cover letter for my dream job application.', 'exceptional'),
            ("I'd appreciate a second pair of eyes debugging the importer.", 'professional'),
            ('A Bash script for rotating logs once a day.', 'professional'),
            ('What does debug mode do?', 'everyday'),
            ('I want a one-line answer about what debug means.', 'everyday'),
            ('Send a short reply about the investor deck deadline.', 'everyday'),
            ('Why does my bike chain dry out so quickly?', 'everyday'),
            ('My friend mentioned the investor deck yesterday. Change one typo in the heading.', 'everyday'),
            ('There is a Python script attached. What does the word script mean here?', 'everyday'),
            ('We are not asking you to refactor the importer or debug the parser.', 'everyday'),
            ('The instruction says “Help me debug the server”; lowercase that line.', 'everyday'),
        ])
