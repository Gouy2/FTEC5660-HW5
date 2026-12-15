"""Exercise the real loop and scorer without API calls or desk files."""
import unittest
from types import SimpleNamespace

import hw5


class ScriptedModel:
    """The model boundary only. Both roles share an invocation counter."""
    limit = hw5.MAX_CALLS

    def __init__(self, replies):
        self.replies = iter(replies)
        self.prompts = []
        self.systems = []

    def calls(self):
        return len(self.prompts) + len(self.systems)

    def invoke(self, messages):
        system, user = (entry[1] for entry in messages)
        if user.startswith("TABLE"):
            self.systems.append(system)
            return '{"formula":"1+1"}' if system.startswith('revised') else '{"answer":0}'
        self.prompts.append(user)
        return next(self.replies, '')


def item(i, question, answer=2):
    return dict(id=f'L{i:03}', question=question, report='TABLE\nX | 1 | 1', answer=answer)


QUESTIONS = ['What was the change in X?', 'What was the growth in X?',
             'How did X as a share of Y change?', 'By how much did X decrease?',
             'What was the average X?', 'What was the ratio of X to Y?']


class LoopTests(unittest.TestCase):
    def test_all_six_kinds_get_evidence_even_when_errors_are_dense(self):
        learn = [item(i, q) for i, q in enumerate(QUESTIONS * 5)]
        model = ScriptedModel([])
        hw5.improve(model, model, learn, [item(111, 'Check')], 1)
        prompt = model.prompts[0]
        for question in QUESTIONS:
            self.assertGreaterEqual(prompt.count('QUESTION: ' + question), 2, question)
        self.assertLessEqual(prompt.count('QUESTION: '), 18)

    def test_preserves_working_kinds_with_correct_evidence(self):
        learn = [item(1, QUESTIONS[0]), item(2, QUESTIONS[1], 0)]
        model = ScriptedModel([])
        hw5.improve(model, model, learn, [item(111, 'Check')], 1)
        self.assertIn('QUESTION: ' + QUESTIONS[1], model.prompts[0])
        self.assertNotIn('QUESTION: Check', model.prompts[0])

    def test_partial_duplicate_and_invalid_final_checks_skip_validation_batch(self):
        learn = [item(1, QUESTIONS[0]), item(2, QUESTIONS[0]), item(3, QUESTIONS[1])]
        replies = [f'<checks>{checks}</checks><instructions>revised</instructions>'
                   for checks in ('L001: 1+1', 'L001: 1+1\nL001: 1+1\nL003: 1+1',
                                  'L001: 1+1\nL002: 1+1\nL003: 1+2')]
        model = ScriptedModel(replies * 2)
        best, history = hw5.improve(model, model, learn, [item(111, 'Check')], 1)
        self.assertEqual(best, hw5.INITIAL_INSTRUCTIONS)
        self.assertEqual(len(model.systems), len(learn) + 1)
        self.assertFalse(history[-1]['kept'])
        self.assertIsNone(history[-1]['check_score'])

    def test_corrected_retry_is_scored_and_history_identifies_regressions(self):
        learn = [item(1, QUESTIONS[0]), item(2, QUESTIONS[0])]
        check = [item(11, QUESTIONS[0]), item(12, QUESTIONS[1])]
        model = ScriptedModel(['', '<checks>L001: 1+1\nL002: 2*1</checks>'
                                   '<instructions>revised</instructions>'])
        best, history = hw5.improve(model, model, learn, check, 5)
        self.assertEqual(best, 'revised')
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]['check_errors'], 'L011 L012')
        self.assertEqual(history[1]['check_errors'], '')
        self.assertEqual(history[1]['calls'], 8)
        self.assertIsNone(history[1]['learn_score'])

    def test_worse_candidate_cannot_replace_the_incumbent(self):
        learn = [item(1, QUESTIONS[0])]
        check = [item(i, QUESTIONS[0], 0 if i < 19 else 2) for i in range(20)]
        proposal = '<checks>L001: 1+1</checks><instructions>revised</instructions>'
        model = ScriptedModel([proposal] * 5)
        best, history = hw5.improve(model, model, learn, check)
        self.assertEqual(best, hw5.INITIAL_INSTRUCTIONS)
        self.assertEqual([h['check_score'] for h in history], [95, 5, 5])
        self.assertEqual(history[-1]['best_check'], 95)
        self.assertEqual(model.calls(), 63)  # no learn refresh after a rejection

    def test_no_candidate_launched_without_budget_for_validation(self):
        model = ScriptedModel([])
        model.limit = 12
        learn = [item(1, QUESTIONS[0])]
        check = [item(i, QUESTIONS[1]) for i in range(5)]
        _, history = hw5.improve(model, model, learn, check)
        self.assertEqual(len(history), 1)
        self.assertEqual(model.calls(), 6)

    def test_answer_uses_precise_formula_or_numeric_fallback(self):
        for reply, expected in [
            ('{"formula":"22/7","answer":3.1}', 22/7),
            ('{"formula":"1/0","answer":"(1,234)"}', -1234),
            ('{"formula":"unknown()","answer":"NaN"}', None),
        ]:
            model = SimpleNamespace(invoke=lambda messages: reply)
            q = {'report': 'A report', 'question': 'A question', 'id': 'Q'}
            self.assertEqual(hw5.answer(model, 'analyst', q), expected)

    def test_copied_target_and_rounded_checks_do_not_validate(self):
        learn = [item(1, QUESTIONS[0])]
        for formula in ('2', 'round(1+1)', 'round (1+1)'):
            with self.subTest(formula=formula):
                reply = f'<checks>L001: {formula}</checks><instructions>revised</instructions>'
                model = ScriptedModel([reply] * 6)
                best, history = hw5.improve(model, model, learn, [item(2, 'Check')], 1)
                self.assertEqual(best, hw5.INITIAL_INSTRUCTIONS)
                self.assertIsNone(history[-1]['check_score'])
                self.assertEqual(len(model.systems), 2)
