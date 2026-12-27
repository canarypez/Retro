"""Regression checks for optimized expression evaluation after static checking."""
from fractions import Fraction
import unittest
from unittest.mock import Mock, patch

from retro_std.language import Library, OPS
from retro_std.typecheck import check


def checked(source):
    library = Library()
    library.collect((f"fold.retro:{i}", line) for i, line in enumerate(source.splitlines(), 1))
    check(library)
    return library


class ConstantFolding(unittest.TestCase):
    def test_recursive_body_evaluates_constant_once(self):
        library = checked("""signature total integer -> number
fn total n = if (eq $n 0) 0 (add (div 1 3) (total (sub $n 1)))
let answer = total 12
emit answer""")
        with patch.dict(OPS, div=Mock(wraps=OPS["div"])):
            self.assertEqual(library.fold_constants(), 1)
            self.assertEqual(library.fold_constants(), 0)
            self.assertEqual(library.resolve().outputs["answer"], 4)
            OPS["div"].assert_called_once_with(Fraction(1), Fraction(3))

    def test_exact_types_closures_and_callback_scope(self):
        source = """names strict
fn scale x = lambda y (mul (add $x $y) (div 2 3))
let shifted = map (scale 1) (list 1 2)
let same = map (lambda x (add 2 3)) (list 1 2)
let yes = eq (mul 2 3) 6
let distinct = eq (eq 1 1) 1
let note = if (eq 2 2) "$not_a_reference" "other"
let rate = div 1 3
emit shifted same yes distinct note rate"""
        library = checked(source)
        self.assertGreater(library.fold_constants(), 0)
        values = library.resolve().outputs
        self.assertEqual(values, checked(source).resolve().outputs)
        self.assertEqual(values["shifted"], (Fraction(4, 3), 2))
        self.assertIs(values["yes"], True)
        self.assertIs(values["distinct"], False)
        self.assertEqual(values["rate"], Fraction(1, 3))
        self.assertEqual(values["note"], "$not_a_reference")

    def test_dead_branches_and_diagnostic_locations(self):
        library = checked("""let ok = if (lt 0 1) (add 1/3 2/3) (div 1 0)
let note = if (eq 0 1) legacy "hello"
fn unused a = if (lt 0 $a) 1 (mod 2 0)
emit ok note""")
        with patch.dict(OPS, div=Mock(side_effect=AssertionError),
                        mod=Mock(side_effect=AssertionError)):
            library.fold_constants()
            self.assertEqual(library.resolve().outputs, {"ok": 1, "note": "hello"})
        self.assertFalse(library.legacy_atom)
        for source in ["let fail = div (add 1 2) 0",
                       "signature half -> integer\nfn half = div 1 2\nlet fail = half"]:
            plain = checked(source)
            optimized = checked(source)
            optimized.fold_constants()
            with self.assertRaises(ValueError) as original:
                plain.resolve()
            with self.assertRaises(ValueError) as actual:
                optimized.resolve()
            self.assertEqual(str(actual.exception), str(original.exception))

