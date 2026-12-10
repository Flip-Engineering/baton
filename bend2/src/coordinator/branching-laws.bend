# The arithmetic of the selection bound (branching-bound.bend). A pair's value
# starts at 1, each paired round multiplies it by that round's factor, and the
# bet of that factor is computed from the earlier rounds only. Every reported
# bound, for a pair and for a selection, is at most 1. Two fixed rounds pin the
# recurrence: bend2/test/branching.py checks that `branch status` reports the
# same values for the same outcomes.
import Base
import ./branching-bound.bend as Bound

law a_pair_without_rounds_has_value_one:
  {Bound.value(Nil{}) == Bound.one() : Bound.Ratio}

def a_pair_without_rounds_has_value_one():
  {==}

law each_round_multiplies_the_value_by_a_factor_bet_on_earlier_rounds:
  for round: Bound.Round
  for +earlier: List<&2, Bound.Round>
  {Bound.value(Con{round, earlier}) == Bound.times(Bound.value(earlier), Bound.factor(Bound.bet_after(Bound.sums(earlier)), round)) : Bound.Ratio}

def each_round_multiplies_the_value_by_a_factor_bet_on_earlier_rounds(round, earlier):
  {==}

law a_shifted_cap_compares_as_its_predecessor:
  for choice: Bool
  for +num: Nat
  for +den: Nat
  {Bound.at_most_one(Bool.pick(Bound.Ratio, choice, Bound.Ratio{1n+num, 1n+den}, Bound.one())) == Bound.at_most_one(Bool.pick(Bound.Ratio, choice, Bound.Ratio{num, den}, Bound.one())) : Bool}

def a_shifted_cap_compares_as_its_predecessor(choice, num, den):
  match choice:
    case True{}:
      {==}
    case False{}:
      {==}

law a_capped_quotient_is_at_most_one:
  for +num: Nat
  for +den: Nat
  {Bound.at_most_one(Bound.cap_parts(num, den)) == True{} : Bool}

def a_capped_quotient_is_at_most_one(num, den):
  match num den:
    case 0n 0n:
      {==}
    case 0n 1n+d:
      {==}
    case 1n+n 0n:
      {==}
    case 1n+n 1n+d:
      Equal.trans(Bool, Bound.at_most_one(Bound.cap_parts(1n+n, 1n+d)), Bound.at_most_one(Bound.cap_parts(n, d)), True{}, a_shifted_cap_compares_as_its_predecessor(Nat.is_le(n, d), n, d), a_capped_quotient_is_at_most_one(n, d))

law a_capped_value_is_at_most_one:
  for +value: Bound.Ratio
  {Bound.at_most_one(Bound.cap(value)) == True{} : Bool}

def a_capped_value_is_at_most_one(value):
  match value:
    case Bound.Ratio{num, den}:
      a_capped_quotient_is_at_most_one(num, den)

law a_pair_bound_is_at_most_one:
  for +rounds: List<&2, Bound.Round>
  {Bound.at_most_one(Bound.pair_bound(rounds)) == True{} : Bool}

def a_pair_bound_is_at_most_one(rounds):
  a_capped_value_is_at_most_one(Bound.reciprocal(Bound.value(rounds)))

law a_selection_bound_is_at_most_one:
  for branches: Nat
  for +pairs: List<&2, List<&2, Bound.Round>>
  {Bound.at_most_one(Bound.selection_bound(branches, pairs)) == True{} : Bool}

def a_selection_bound_is_at_most_one(branches, pairs):
  a_capped_value_is_at_most_one(Bound.times(Bound.whole(branches), Bound.reciprocals(pairs)))

def win() -> Bound.Round:
  Bound.Round{Bound.one(), Bound.zero()}

def loss() -> Bound.Round:
  Bound.Round{Bound.zero(), Bound.one()}

# Two wins: the first bet is 0, the second is truncated to 1, so the value is
# 1 * 3/2.
law two_wins_have_value_three_halves:
  {Bound.same(Bound.value([win(), win()]), Bound.Ratio{3n, 2n}) == True{} : Bool}

def two_wins_have_value_three_halves():
  {==}

# Win, loss, win, win (newest first below): bets 0, 1, 0 and 32/49, so the
# value is 1 * 1/2 * 1 * 65/49 = 65/98.
law win_loss_win_win_has_value_65_over_98:
  {Bound.same(Bound.value([win(), win(), loss(), win()]), Bound.Ratio{65n, 98n}) == True{} : Bool}

def win_loss_win_win_has_value_65_over_98():
  {==}
