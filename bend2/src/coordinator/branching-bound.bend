import Base

# Exact arithmetic of the selection bound that `branch select` and
# `branch status` report. The read in branching-model.bend evaluates the same
# recurrence over the recorded outcomes in SQLite double precision; this module
# states it over exact non-negative rationals so that its laws reduce
# (branching-laws.bend).
#
# For a selected branch s and a rejected branch r, evaluation round k pairs the
# outcomes x_s,k and x_r,k in [0, 1]. Write y_k = (1 + x_s,k - x_r,k) / 2 in
# [0, 1]. Under the hypothesis that s is no better than r, the mean of y_k is at
# most 1/2. The pair's value after n paired rounds is
#
#   K_n = product over k <= n of (1 + lambda_k * (y_k - 1/2))
#
# with lambda_k in [0, 1] computed from rounds 1 .. k-1 only. This is the
# capital process of Waudby-Smith and Ramdas (2023), Section 4, equation (23),
# with m = 1/2 and the one-sided bet lambda_k >= 0; under the hypothesis it is a
# non-negative supermartingale that starts at 1. By Ville's inequality the
# probability that it ever reaches 1/alpha is at most alpha.
#
# lambda_k is the aGRAPA bet (Waudby-Smith and Ramdas 2023, Appendix B.3)
#
#   lambda_k = (mu_k-1 - 1/2) / (sigma2_k-1 + (mu_k-1 - 1/2)^2)
#
# truncated to [0, c/m] with c = 1/2 (their default truncation level), which is
# [0, 1] here. mu and sigma2 are their regularized predictable estimates,
# equation (26):
#
#   mu_t     = (1/2 + sum over i <= t of y_i) / (t + 1)
#   sigma2_t = (1/4 + sum over i <= t of (y_i - mu_i)^2) / (t + 1)
#
# Because 1 - lambda/2 >= 1/2, every factor 1 - lambda/2 + lambda * y is
# positive, and every subtraction below has a minuend at least its subtrahend.

type Ratio is Data:
  Ratio{num: Nat, den: Nat}

# Outcomes of one paired evaluation round, each in [0, 1].
type Round is Data:
  Round{selected: Ratio, rejected: Ratio}

# The running sums of the paired rounds seen so far: their count, the sum of
# y_i, and the sum of (y_i - mu_i)^2.
type Sums is Data:
  Sums{count: Nat, total: Ratio, spread: Ratio}

def gcd(fuel: Nat, +a: Nat, +b: Nat) -> Nat:
  match fuel:
    case 0n:
      a
    case 1n+rest:
      match b:
        case 0n:
          a
        case 1n+smaller:
          gcd(rest, b, Nat.mod(a, b))

def reduced(+divisor: Nat, +num: Nat, +den: Nat) -> Ratio:
  match divisor:
    case 0n:
      Ratio{num, den}
    case 1n+smaller:
      Ratio{Nat.div(num, divisor), Nat.div(den, divisor)}

def lowest(+num: Nat, +den: Nat) -> Ratio:
  reduced(gcd(Nat.add(num, den), num, den), num, den)

def zero() -> Ratio:
  Ratio{0n, 1n}

def one() -> Ratio:
  Ratio{1n, 1n}

def half() -> Ratio:
  Ratio{1n, 2n}

def quarter() -> Ratio:
  Ratio{1n, 4n}

def whole(n: Nat) -> Ratio:
  Ratio{n, 1n}

def times(a: Ratio, b: Ratio) -> Ratio:
  match a b:
    case Ratio{an, ad} Ratio{+bn, +bd}:
      lowest(Nat.mul(an, bn), Nat.mul(ad, bd))

def plus(a: Ratio, b: Ratio) -> Ratio:
  match a b:
    case Ratio{an, +ad} Ratio{+bn, +bd}:
      lowest(Nat.add(Nat.mul(an, bd), Nat.mul(bn, ad)), Nat.mul(ad, bd))

# a - b where a >= b.
def minus(a: Ratio, b: Ratio) -> Ratio:
  match a b:
    case Ratio{an, +ad} Ratio{+bn, +bd}:
      lowest(Nat.sub(Nat.mul(an, bd), Nat.mul(bn, ad)), Nat.mul(ad, bd))

def over(a: Ratio, b: Ratio) -> Ratio:
  match a b:
    case Ratio{an, ad} Ratio{+bn, +bd}:
      lowest(Nat.mul(an, bd), Nat.mul(ad, bn))

def at_most(a: Ratio, b: Ratio) -> Bool:
  match a b:
    case Ratio{an, ad} Ratio{+bn, +bd}:
      Nat.is_le(Nat.mul(an, bd), Nat.mul(bn, ad))

def same(a: Ratio, b: Ratio) -> Bool:
  match a b:
    case Ratio{an, ad} Ratio{+bn, +bd}:
      Nat.is_eq(Nat.mul(an, bd), Nat.mul(bn, ad))

def distance(+a: Ratio, +b: Ratio) -> Ratio:
  Bool.pick(Ratio, at_most(a, b), minus(b, a), minus(a, b))

def square(+a: Ratio) -> Ratio:
  times(a, a)

def reciprocal(a: Ratio) -> Ratio:
  match a:
    case Ratio{num, den}:
      Ratio{den, num}

def at_most_one(a: Ratio) -> Bool:
  match a:
    case Ratio{num, den}:
      Nat.is_le(num, den)

# min(1, num/den).
def cap_parts(+num: Nat, +den: Nat) -> Ratio:
  Bool.pick(Ratio, Nat.is_le(num, den), Ratio{num, den}, one())

def cap(a: Ratio) -> Ratio:
  match a:
    case Ratio{+num, +den}:
      cap_parts(num, den)

def centred(round: Round) -> Ratio:
  match round:
    case Round{selected, rejected}:
      times(plus(minus(one(), rejected), selected), half())

def mean(count: Nat, total: Ratio) -> Ratio:
  over(plus(half(), total), whole(1n+count))

def variance(count: Nat, spread: Ratio) -> Ratio:
  over(plus(quarter(), spread), whole(1n+count))

def record(seen: Sums, +y: Ratio) -> Sums:
  match seen:
    case Sums{+count, total, spread}:
      +next : Ratio = plus(total, y)
      Sums{1n+count, next, plus(spread, square(distance(y, mean(1n+count, next))))}

# Rounds are listed newest first; sums(rounds) covers every listed round.
def sums(rounds: List<&2, Round>) -> Sums:
  match rounds:
    case Nil{}:
      Sums{0n, zero(), zero()}
    case Con{round, earlier}:
      record(sums(earlier), centred(round))

def raised(+gap: Ratio, spread: Ratio) -> Ratio:
  +ratio : Ratio = over(gap, plus(spread, square(gap)))
  Bool.pick(Ratio, at_most(ratio, one()), ratio, one())

def bet(+estimate: Ratio, spread: Ratio) -> Ratio:
  Bool.pick(Ratio, at_most(estimate, half()), zero(), raised(minus(estimate, half()), spread))

# The bet on the next round, from the sums of the earlier rounds only.
def bet_after(seen: Sums) -> Ratio:
  match seen:
    case Sums{+count, total, spread}:
      bet(mean(count, total), variance(count, spread))

def factor(+stake: Ratio, +round: Round) -> Ratio:
  plus(minus(one(), times(stake, half())), times(stake, centred(round)))

# The pair's value; rounds are listed newest first.
def value(+rounds: List<&2, Round>) -> Ratio:
  match rounds:
    case Nil{}:
      one()
    case Con{round, +earlier}:
      times(value(earlier), factor(bet_after(sums(earlier)), round))

def pair_bound(+rounds: List<&2, Round>) -> Ratio:
  cap(reciprocal(value(rounds)))

def reciprocals(+pairs: List<&2, List<&2, Round>>) -> Ratio:
  match pairs:
    case Nil{}:
      zero()
    case Con{rounds, rest}:
      plus(reciprocal(value(rounds)), reciprocals(rest))

# The bound for a selection among `branches` branches: the sum of the reciprocal
# pair values over the rejected branches, times the number of branches so that
# it holds for a selection made after the outcomes were seen.
def selection_bound(branches: Nat, +pairs: List<&2, List<&2, Round>>) -> Ratio:
  cap(times(whole(branches), reciprocals(pairs)))
